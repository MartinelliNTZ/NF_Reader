# Reformulação do extrator de notas fiscais (NF-e / DANFE)

Documento de entrega: **diagnóstico**, **arquitetura nova**, **comparativo
antes/depois nos PDFs do lote**, **testes** e **instruções de execução**.

---

## 1. Diagnóstico técnico: por que o algoritmo antigo errava

O arquivo `core/extrair_notas.py` original (guardado em
`_backup/extrair_notas_antes.py`) fazia tudo numa única passagem, com
`if`s encadeados sobre coordenadas absolutas. Os erros observados não eram
"falta de uma regex": eram **estruturais**.

| # | Erro estrutural | Consequência real (arquivos do lote) |
|---|---|---|
| 1 | **Linha do OCR ≠ item.** Um item só era reconhecido quando `codigo` **e** `descricao` caíam na MESMA linha agrupada com tolerância fixa de 28 px. | `8646.pdf`: "Granulado" (linha de baixo) virou **um segundo produto** com os valores de imposto do item verdadeiro (`qtde=2152.94`, `vt=12664.37`). `8649.pdf`: 2 itens, um deles **sem descrição**. |
| 2 | **Pedacos de uma celula ordenados por `x`** (e não por `(y, x)`). | `8645.pdf`/`8696.pdf`: descrição `"Granulado FosfatoMonoamonico..."` — a característica ia para a FRENTE do nome. |
| 3 | **Colunas reconhecidas por substring exata do cabeçalho.** `VLRLNIT`, `VLRUNTT`, `VLRUNT`, `GCICMS`, `QINN` não casavam com `VLR UNIT`/`VLRICMS`/`UNID`. | O preço unitário caía na coluna `DESC` e só era "recuperado" depois por heurística (`desconto >= 100`); a `UNID` recebia `"TON 37,0000"`. |
| 4 | **Nenhuma coluna inferida pelos DADOS**: quando o rótulo `QTDE`/`CFOP` não era lido, o valor simplesmente não era encontrado. | `8645.pdf` (sem `QTDE` no cabeçalho): `quantidade = None`. `8647.pdf`: sem `UND` legível, `unidade = None`. |
| 5 | **"Reparo" destrutivo de chave.** `_reparar_ou_reconstruir` testava **todos os dígitos 0–9 em todas as 44 posições** até o módulo 11 passar, e ainda remontava a chave com o CNPJ lido. Um DV válido era tratado como prova suficiente. | `8647.pdf`: chave `212207...3618` (cUF=**21 = MA**) aceita como `chave_valida: true` quando o emitente é de **MT (51)**. `8649.pdf`: chave `612207...` (cUF=**61**, inexistente). `8662.pdf`: `252207...` (cUF=25 = PB). Os três são chaves **falsas** que passaram no DV. |
| 6 | **A chave (não validada) era a chave do dicionário JSON.** | Registros indexados por chave falsa: numa reexecução com a chave correta nasceria **duplicata** da mesma nota. |
| 7 | **Único critério de validação da chave: o DV.** UF, modelo, CNPJ, série, número e ano/mês embutidos não eram confrontados com o documento. | Uma chave válida por acidente passava como verdadeira. |
| 8 | **Transportadora com janela fixa de y (1450–1760).** | `transportadora` nula em 5 das 8 notas (`8645/8646/8649/8662/8696`) — o bloco estava em ~1150–1420. |
| 9 | **Peso: primeiro número perto do rótulo.** A janela cortava o valor e o critério genérico escolhia a inscrição estadual impressa **acima** do rótulo. | `8649.pdf`: `peso_liquido` lido como `254783430` (IE da transportadora) e descartado pelo teste de faixa → campo vazio. |
| 10 | **`dados_adicionais` ordenado alfabeticamente** (`dados_extra.sort()`). | Perdia a ordem de leitura e misturava o canhoto da transportadora (`CNPJ:06.308.626... EMPRESA:... ASSINATURA/CARIMBO`). |
| 11 | **`status_extracao = "completa"` exigia apenas DV + campos nucleares.** | `8646.pdf` e `8649.pdf` (com itens falsos/sem descrição) foram marcados **completos**. |
| 12 | **Nenhuma normalização/classificação do produto.** | Saía `"FosfatoMonoamonico11%N-52%P205-"`: sem `P2O5`, sem nome padronizado, sem categoria, com `Obs:`/`Lote:` colados na descrição. |
| 13 | **Saída sem procedência.** | Impossível saber de onde veio cada valor, qual método foi usado ou quanto se pode confiar nele. |

Nada disso se corrige "ajustando uma regex": o problema é a **arquitetura**
(leitura, interpretação espacial, segmentação, escolha de candidatos e
validação misturadas, com o DV como única prova).

---

## 2. Arquitetura reformulada (etapas independentes e testáveis)

```
core/leitura_documento.py       Etapa A/B  leitura (nativo x OCR), bbox,
                                           confianca, posicoes normalizadas,
                                           qualidade do texto, releitura de regiao
core/tabela_produtos.py         Etapa C/D  secoes, linhas, colunas, celulas, itens
core/extrair_notas.py           Etapa E    rotulos/valores, chave, numero, serie,
                                           datas, blocos, pesos, auditoria
core/validar_fiscal.py          Etapa F    chave (DV + UF + modelo + CNPJ + serie
                                           + numero + ano/mes), numero da NF,
                                           consistencias
core/classificador_produtos.py             descricao_original, nome normalizado,
                                           categoria, subcategoria, formulacao
```

### 2.1 Etapa A — Leitura (nativo x OCR)

* O texto nativo é lido com **PyMuPDF** preservando o **bounding box**.
* A **qualidade do texto nativo** é avaliada (volume de caracteres + presença de
  rótulos obrigatórios). Só quando o nativo não basta o **RapidOCR** entra — e
  fica-se com a leitura de maior volume de texto (nunca a pior).
* `reler_regiao()` permite **nova leitura ampliada** (2,5×) de uma faixa crítica
  (a faixa da chave) quando a confiança é baixa; as coordenadas voltam ao
  sistema da página.
* Coordenadas: o OCR trabalha em **pixels na resolução pedida** (`--dpi`, padrão
  300) e o texto nativo é convertido para o mesmo sistema (`dpi/72`).

### 2.2 Etapa B — Interpretação espacial

Cada token guarda `texto`, `pagina`, `x/y` (centro), `x0,x1,y0,y1` (bounding
box), `altura`, `largura`, `conf`, `x_rel`/`y_rel` (posição relativa ao tamanho
da página) — o que permite comparar documentos com escalas diferentes.

### 2.3 Etapa C — Seções

`detectar_secoes()` localiza as **âncoras de texto** de cada bloco
(`DADOS DO PRODUTO/SERVICOS`, `DADOS ADICIONAIS`, `DESTINATARIO/REMETENTE`,
`TRANSPORTADOR/VOLUMES TRANSPORTADOS`, `INFORMACOES COMPLEMENTARES`) e
`regiao_produtos()` delimita a tabela. **Nenhuma janela fixa de um emissor.**

### 2.4 Etapa D — Reconstrução da tabela

1. **Linhas físicas** por distância entre tokens vizinhos, com tolerância
   derivada da **altura mediana do texto** (ou do DPI) — não um número mágico.
2. **Colunas** por rótulo do cabeçalho, com tolerância a deformações do OCR
   (`VLRUNTT`, `VLRLNIT`, `GCICMS`, `ALIOLO`…) e, quando o rótulo se perde,
   **inferidas pelos próprios dados** (unidade, código, NCM, CFOP, origem,
   quantidade), respeitando a ordem canônica e a vizinhança das colunas.
3. **Células** atribuídas por **minimização da distância horizontal sujeita à
   ordem canônica das colunas** (programação dinâmica) — é isso que devolve o
   valor à coluna certa quando `QTDE`/`CFOP`/`UND` não foram lidos.
4. Os pedaços de uma célula são ordenados por **(y, x)** (ordem de leitura), não
   por `x`.
5. **Segmentação de itens** (as regras que eliminam os produtos falsos):
   * linha com **código + descrição** (ou descrição + valor numérico) **abre**
     um item;
   * linha **só com texto** (ex.: "Granulado") é **continuação** do item
     anterior — nunca item novo;
   * linha **só com números** (bandas de imposto separadas pelo OCR) entra no
     item corrente;
   * observações (`Obs:`, `Lote`, `Reg. MAPA`, `APLICACAO VIA SOLO`) são
     **separadas** da descrição (inclusive quando coladas na mesma célula, caso
     do `8649.pdf`) e guardadas em `observacoes`, `lote` e `registro_mapa`;
   * item **só existe com descrição textual** (ou código + valor); o resto é
     descartado e registrado em
     `auditoria.tabela_produtos.itens_descartados`.

### 2.5 Etapa E — Candidatos e evidências

* Quantidade / valor unitário / valor total são escolhidos pela **identidade
  aritmética** `quantidade × valor unitário = total`, considerando as leituras
  plausíveis de cada token do OCR (ex.: `48.000` é 48,0 **ou** 48000 — quem
  decide é a conta). Sem solução, o texto cru é preservado e o item é
  **sinalizado** — nunca se inventa um número "coerente".
* O código comercial tem correção de confusões **com evidência**
  (`PO15`/`POIS` → `P015`), preservando o que foi lido em `codigo_original`.
* A célula `DESC` entra como fonte alternativa do preço unitário (deslocamento
  clássico do OCR), agora dentro do resolvedor aritmético.
* Pesos: o valor é procurado na **coluna do rótulo** e o *fallback* nunca aceita
  um número impresso **acima** do rótulo — era assim que a inscrição estadual da
  transportadora (`254783430`) virava "peso líquido" no `8649.pdf`.

### 2.6 Etapa F — Validação cruzada (o coração da confiabilidade)

**Chave de acesso** — aceita somente com **DV válido E confirmação cruzada**:

| Verificação | Regra |
|---|---|
| 44 dígitos | tamanho exato |
| dígito verificador | módulo 11 |
| código da UF | precisa existir na tabela do IBGE |
| UF x emitente | deduzida do endereço do emitente (`Cidade-UF-CEP`) |
| modelo | precisa ser 55 (NF-e) |
| CNPJ do emitente | contido nos dígitos 7–20 |
| série e número | contidos na chave |
| ano/mês | compatíveis com a data de emissão |

Recuperações **admitidas** (todas registradas em `chave_metodo`):

1. faixa do OCR com caracteres confundidos (`O/0`, `I/1`, `S/5`, `B/8`, `Z/2`,
   `G/6`, `'→1`) — os dígitos originais ficam em `auditoria.faixas_chave`;
2. janela deslocada dentro de uma faixa longa (o OCR colou o rótulo ao valor);
3. **DV recalculado** quando os **43 dígitos aparecem completos** e a estrutura
   (UF, modelo, CNPJ, série, número) **confere com o documento**.

O que **deixou de existir**: varrer todos os dígitos 0–9 em todas as 44 posições
até o DV passar. Uma chave com DV válido mas incompatível com os demais campos é
**rejeitada** (`8647.pdf`: a chave `212207…` não é mais aceita) e, se nada
sobrar, `chave_de_acesso = null`, candidatos preservados em
`chave_candidatos`, `chave_confianca = "baixa"` e `status_extracao = "parcial"`
(`8649.pdf`).

**Número da NF**: lido apenas do campo `N. da NF` (ou do `nNF` embutido na chave
confirmada) e confrontado com a chave; zeros à esquerda preservados em
`numero_nota` e a forma numérica em `numero_nota_normalizado`.

**Consistências** (`validar_consistencia`): pesos (bruto = 0 com líquido > 0;
bruto < líquido; ausentes), `quantidade × valor unitário` vs total do item, soma
dos itens vs total da nota, duplicidade de itens, item sem descrição, unidade
ausente, volume (litros) vs peso. A conversão **tonelada → kg** serve apenas
para conferência e é registrada em `peso_estimado_kg` (valor **derivado**), sem
substituir um peso fiscal ausente.

### 2.7 Classificação dos insumos

`core/classificador_produtos.py` mantém **dois campos separados**:

* `descricao_original` — texto do OCR com **mínima intervenção**: espaços entre
  palavras/concentrações coladas, notação química (`P205` → `P2O5`,
  `K20` → `K2O`) e grafia de palavras conhecidas. **Nada é acrescentado nem
  removido** do documento.
* `nome_produto_normalizado` — nome comercial/técnico padronizado, preenchido
  **somente com evidência suficiente** (ex.: `Fosfato Monoamônico (MAP)`).

Mais `categoria`, `subcategoria`, `formulacao`, `confianca_classificacao`,
`caracteristicas`, `evidencias_classificacao` e `revisao_manual`. O **NCM nunca
nomeia** um produto: entra apenas como evidência complementar (o conflito é
registrado em `evidencias_classificacao`). Categorias implementadas:
fertilizantes minerais (nitrogenado, fosfatado, potássico, formulado, simples,
com micronutrientes), orgânicos, organominerais, corretivos (dolomítico,
calcítico), condicionadores (gesso agrícola), sementes (soja, milho, algodão,
feijão, pastagem…), material de propagação, defensivos (herbicida, fungicida,
inseticida, acaricida, nematicida, adjuvante), produtos biológicos (inoculante,
bioinseticida…), combustíveis (diesel S10/S500, gasolina, etanol, ARLA 32),
lubrificantes, outros insumos e **não classificado** — a estrutura é extensível
por lista (`REGRAS`, `LEXICO_ORTOGRAFICO`, `CATEGORIAS`).

### 2.8 Auditoria, status e deduplicação

* `auditoria` guarda, para cada campo prioritário, **valor original →
  normalizado, método, confiança, página/posição da evidência e alertas**; para
  cada produto, o mesmo + descrição original, nome normalizado, categoria,
  subcategoria, confiança e evidências.
* `status_extracao` continua `"completa"`/`"parcial"`, mas as regras mudaram:
  só é **completa** com a chave **confirmada**, os campos nucleares presentes,
  pelo menos um produto **com descrição** e **sem itens duplicados**. Além disso,
  `revisao_manual` e `alertas` sinalizam o que precisa de conferência — por
  exemplo, `peso bruto = 0` com peso líquido positivo é uma inconsistência do
  **documento** (não da extração) e fica registrada como alerta.
* **Deduplicação**: o registro é identificado por `id_documento`
  (nome do arquivo + SHA-1 do conteúdo), com `caminho_relativo` e `hash_arquivo`
  como apoio. A chave de acesso só vira identificador quando **confirmada**;
  caso contrário usa-se `ARQ-<id>`. `procurar_registro()` encontra a mesma nota
  entre execuções (por id, hash, caminho ou chave confirmada) e
  `fundir_registro()` atualiza o registro **sem apagar dado válido**: o que foi
  preservado aparece em `campos_preservados` (+ alerta), trocas de chave ficam em
  `historico` e a chave antiga é mantida em `chave_candidatos` como candidata
  legada.

---

## 3. Comparativo antes/depois nos PDFs do lote

> Método: o "antes" é a execução do código original — preservado em
> `_backup/extrair_notas_antes.py`, executável a partir dessa cópia — sobre os
> 8 PDFs; o "depois" é a execução do código novo sobre os mesmos PDFs (OCR a
> 300 dpi), registrada em `notas_fiscales.json`. As tabelas abaixo citam os
> valores conferidos arquivo por arquivo.

### 3.1 Produtos (prioridade máxima)

| Arquivo | ANTES | DEPOIS |
|---|---|---|
| 8643 | 1 item, `descricao="FosfatoMonoamonico11%N-52%P205- Granulado"`, sem nome normalizado | 1 item, `descricao_original="Fosfato Monoamônico 11% N - 52% P2O5 - Granulado"`, `nome_produto_normalizado="Fosfato Monoamônico (MAP)"`, `Fertilizante mineral/Fosfatado`, `formulacao="11% N - 52% P2O5"`, confiança **alta** |
| 8645 | 1 item, descrição **fora de ordem**: `"Granulado FosfatoMonoamonico11%N-52%P205"` | 1 item, ordem correta: `"Fosfato Monoamônico 11% N - 52% P2O5 - Granulado"` |
| 8646 | **2 itens**: o 2º era `"Granulado"` com `qtde=2152.94` e `valor_total=12664.37` (valores de **imposto** do 1º item!) | **1 item**, descrição completa, valores corretos |
| 8647 | 1 item ok (mas chave inválida) | 1 item, descrição completa + chave corrigida |
| 8649 | **2 itens**: `#1 "Granulado"`, `#2 descricao=null` com `vu=12664.37` e `vt=215380.4` (valores deslocados de coluna) | **1 item** com descrição completa, `qtde=37`, `vu=5821.0919`, `vt=215380.4` |
| 8662 | 1 item ok | 1 item + classificação |
| 8694 | 1 item ok | 1 item + classificação |
| 8696 | 1 item, descrição fora de ordem (`"Granulado Fosfato…"`) | 1 item, ordem correta |

Nenhum item foi perdido e **nenhum produto falso sobrou**: 8 arquivos → 8 itens
(exatamente um por nota, que é o conteúdo real dessas DANFEs).

### 3.2 Chave de acesso

| Arquivo | ANTES | DEPOIS |
|---|---|---|
| 8643 / 8646 / 8696 | `512207…` (corretas, DV ok) | iguais, `chave_confianca="alta"` |
| 8645 / 8694 | corretas | iguais, `chave_confianca="media"` (a faixa do OCR vinha com caracteres colados/confundidos; `chave_metodo` registra "janela deslocada") |
| 8647 | **`21220723704333000601550010000086471969573618`** — DV válido, mas cUF **21 (MA)** com emitente em **MT** → chave FALSA aceita como `chave_valida: true` | `51220723704333000601550010000086471969573617` (`chave_metodo="DV recalculado sobre 43 digitos (estrutura conferida)"`, confiança média); a chave antiga fica em `chave_candidatos`/`historico` |
| 8649 | **`61220723704333000601550010000086491076822486`** — cUF **61** (inexistente) | `chave_de_acesso: null` + `chave_candidatos` com a faixa lida (42 dígitos) e `status_extracao="parcial"` |
| 8662 | **`25220723704333000601550010000086621362784278`** — cUF **25 (PB)** | `51220723704333000601550010000086621362784278` (o `'` do OCR era o dígito `1`) |

### 3.3 Pesos, número e série

| Campo | ANTES | DEPOIS |
|---|---|---|
| `peso_liquido` 8649 | **null** (o critério pegava `254783430`, IE da transportadora, e o descartava por faixa) | `37000.0` (coluna do rótulo; nunca aceita número **acima** do rótulo) |
| `peso_bruto` | `0` nas 8 notas | `0` nas 8 + **alerta** "peso bruto = 0 com peso líquido > 0" |
| `peso_estimado_kg` | não existia | derivado (ex. 37000 kg) para **conferência**, sem substituir o campo fiscal |
| `numero_nota` | `008643`/`8645`… (lidos, mas sem confronto com a chave) | ids + `numero_nota_normalizado` + conferência com o `nNF` da chave |
| `transportadora` | nula em **5 de 8** notas (janela fixa) | preenchida em **7 de 8** (janela ancorada no título do bloco); a 8ª (`8646`) tem o bloco sem CNPJ legível no OCR |

### 3.4 Qualidade declarada (status)

| | ANTES | DEPOIS |
|---|---|---|
| `status_extracao` | **8/8 "completa"** — inclusive as notas com chave falsa e produtos falsos | 7 "completa" + **1 "parcial"** (`8649`, chave não confirmada) |
| `revisao_manual` / `alertas` | não existiam | presentes (ex.: peso bruto = 0; chave ilegível) |
| Procedência | não existia | `auditoria` por campo + por item (valor original → normalizado, método, confiança, página/posição) |
| Identificação do registro | a chave (mesmo falsa) era a chave do dicionário | `id_documento` (arquivo + SHA-1) + chave só quando **confirmada**; deduplicação por id/hash/caminho |

### 3.5 O que continua igual (compatibilidade)

* continua um JSON acumulador `{chave_de_acesso: registro}` (com `ARQ-<id>`
  apenas quando a chave não é confirmada);
* os campos antigos permanecem (`arquivo`, `paginas`, `chave_de_acesso`,
  `chave_valida`, `modelo`, `numero_nota`, `serie`, `data_emissao`,
  `data_entrada_saida`, `hora_entrada_saida`, `valor_da_nota`,
  `natureza_da_operacao`, `protocolo_autorizacao`, `qr`, `emitente`,
  `destinatario`, `transportadora`, `peso_bruto`, `peso_liquido`, `produtos[]`,
  `volume_litros`, `dados_adicionais`, `texto_ocr`, `origem_texto`,
  `status_extracao`, `motivo_extracao_parcial`) — os novos campos são
  **aditivos**;
* a linha de comando e a UI (`NF_reader.py`) continuam funcionando: os nomes
  públicos usados por ela (`carregar_json`, `salvar_json`, `processar_pdf`,
  `ler_paginas_texto`, `obter_engine_ocr`, `generar_reporte`) foram preservados;
* o CSV ganhou colunas novas (`produto_nome_normalizado`, `produto_categoria`,
  `produto_formulacao`, `id_documento`, `chave_metodo`, `revisao_manual`,
  `alertas`…), sem remover nenhuma das anteriores.

---

## 4. Instruções de execução

### 4.1 Dependências

```powershell
pip install pymupdf opencv-python rapidocr-onnxruntime
```

`numpy` vem com o `opencv-python`. Ambiente validado: **Python 3.12**,
PyMuPDF 1.28.2, OpenCV 5.0.0, NumPy 2.5.2, RapidOCR (onnxruntime). A UI
(`NF_reader.py`) exige `PySide6`. Nada de serviços pagos ou APIs externas.

### 4.2 Arquivos criados / alterados

| Arquivo | Situação |
|---|---|
| `core/extrair_notas.py` | **reescrito** (orquestra as Etapas A–F; mantém API e CLI) |
| `core/leitura_documento.py` | **novo** (Etapas A/B) |
| `core/tabela_produtos.py` | **novo** (Etapas C/D/E) |
| `core/classificador_produtos.py` | **novo** (classificação/padronização) |
| `core/validar_fiscal.py` | **novo** (chave, número, consistências) |
| `core/generar_csv.py` | **alterado** (colunas novas; nenhuma removida) |
| `core/normalizar_numeros.py` | **alterado** (só `valor_total_dos_produtos` entrou em `CAMPOS_NOTA`/`RANGOS_CAMPOS`) |
| `core/rastreio.py`, `core/ui_main.py` | **inalterados** |
| `tests/…` | **novo** (`run_tests.py`, `util_testes.py`, `gerar_fixtures.py`, `fixtures_ocr.json`, `test_*.py`) |
| `teste_peso_liquido.py` | **inalterado** (continua passando) |
| `_backup/extrair_notas_antes.py` | cópia do código original (referência) |
| `_notas_fiscales_BACKUP.json` | backup do JSON anterior à migração |

### 4.3 Processamento em lote (mesma CLI de antes)

```powershell
python core/extrair_notas.py --raiz . --json notas_fiscales.json --log rastreio_extracao.log
python core/extrair_notas.py --raiz . --dpi 400            # outra resolução
python core/extrair_notas.py --raiz . --sem-ocr            # só PDFs com texto nativo
python core/extrair_notas.py --raiz . --so-novas           # não atualizar o que já existe
```

O comportamento geral é o mesmo de antes: percorre `--raiz` recursivamente,
atualiza o JSON a cada PDF e imprime um resumo; PDFs sem chave **não** são
descartados (ficam como `parcial`, com o motivo).

### 4.4 Testes

```powershell
python tests/run_tests.py                 # todos (unittest, sem pytest)
python tests/run_tests.py -v              # detalhado
python tests/run_tests.py test_tabela_produtos   # um módulo
python core/classificador_produtos.py     # autoteste do classificador
python core/validar_fiscal.py             # autoteste do validador fiscal
python core/normalizar_numeros.py         # autoteste do parser numérico BR
python teste_peso_liquido.py              # testes legados do volume em litros
```

As fixtures (`tests/fixtures_ocr.json`) congelam o **texto do OCR** das notas
deste lote; para regenerá-las a partir de um JSON já extraído:

```powershell
python tests/gerar_fixtures.py _notas_fiscales_BACKUP.json
```

**Importante**: os testes de segmentação validam o algoritmo sobre o **texto do
OCR armazenado** (determinístico e rápido). A validação sobre o **PDF original**
é feita rodando `core/extrair_notas.py` (OCR real) — foi assim que o comparativo
da seção 3 foi produzido.

### 4.5 CSV e interface

```powershell
python core/generar_csv.py --json notas_fiscales.json --csv notas_fiscais.csv
python NF_reader.py            # interface (inalterada)
```

### 4.6 Migração do JSON antigo

1. O JSON anterior foi copiado para `_notas_fiscales_BACKUP.json`.
2. Ao rodar o extrator novo, cada registro antigo é localizado por
   `arquivo`/`caminho` (ou hash) e **migrado** para a chave confirmada; para a
   nota sem chave válida é criada a identificação `ARQ-<id>`. O console lista
   cada migração e o log registra `registro migrado <antigo> -> <novo>`.
3. Dados válidos não são apagados: o que existia e não foi recuperado fica em
   `campos_preservados` (com alerta) e a chave anterior fica em `historico` +
   `chave_candidatos` (marcada `legado: true`).
4. Para desfazer: `Copy-Item _notas_fiscales_BACKUP.json notas_fiscales.json`.

### 4.7 Onde olhar no JSON

```jsonc
{
  "<chave-ou-ARQ-id>": {
    "id_documento": "8643-1f3c…",       // identificacao estavel (arquivo + hash)
    "hash_arquivo": "1f3c…",            // SHA-1 do conteudo
    "chave_de_acesso": "5122…",
    "chave_valida": true,
    "chave_metodo": "leitura direta (44 digitos)",
    "chave_confianca": "alta",
    "chave_candidatos": [ { "chave": "…", "dv_valido": true,
                            "confirmada": true,
                            "checks": { "cnpj": true, "numero": true } } ],
    "status_extracao": "completa",
    "revisao_manual": true,
    "alertas": ["peso bruto = 0 com peso liquido > 0 - ..."],
    "peso_estimado_kg": 37000.0,
    "auditoria": {
      "chave_de_acesso": { "valor_original": "…",
                           "valor_normalizado": "…", "metodo": "…",
                           "confianca": "alta",
                           "evidencia": { "pagina": 1, "x": 0, "y": 0 } },
      "produtos": [ { "item": 1,
                      "descricao_original": "…",
                      "nome_produto_normalizado": "Fosfato Monoamônico (MAP)",
                      "categoria": "Fertilizante mineral",
                      "valores_coerentes": true } ],
      "tabela_produtos": { "colunas": ["codigo", "descricao", "…"],
                           "colunas_inferidas": ["quantidade"],
                           "tolerancia_linha": 19.8,
                           "itens_descartados": [] }
    },
    "produtos": [ { "codigo": "P015", "codigo_original": null,
                    "descricao_original": "Fosfato Monoamônico 11% N - 52% P2O5 - Granulado",
                    "nome_produto_normalizado": "Fosfato Monoamônico (MAP)",
                    "categoria": "Fertilizante mineral",
                    "subcategoria": "Fosfatado",
                    "formulacao": "11% N - 52% P2O5",
                    "confianca_classificacao": "alta", "revisao_manual": false,
                    "observacoes": ["Obs:FERT.MINERALSIMPLES,APLICACAO"],
                    "lote": "IMP197022",
                    "registro_mapa": "PR0015695 000026" } ]
  }
}
```

### 4.8 Limitações conhecidas (o que **não** é inventado)

* Em `8649.pdf` a faixa da chave tem **42 dígitos** (o OCR perdeu 2). O
  algoritmo **não** inventa a chave: o campo fica nulo, os candidatos são
  preservados e a nota é marcada como `parcial`. A nova leitura ampliada da
  faixa (`reler_regiao`) é tentada automaticamente (e confirma os mesmos 42
  dígitos); se continuar ilegível, nada é completado por dedução.
* Em `8647.pdf` a chave foi recuperada recalculando o DV sobre 43 dígitos
  estruturalmente confirmados (UF/CNPJ/série/número/ano-mês) — a releitura
  ampliada da faixa devolve exatamente os mesmos dígitos. Fica registrado em
  `chave_metodo` com confiança **média**: é a melhor evidência do documento, não
  uma certeza.
* `transportadora` depende de o OCR ter lido o CNPJ do bloco (em `8646.pdf` não
  foi lido). `lote`/`registro_mapa` são **secundários**: o texto completo da
  observação é sempre mantido em `observacoes`.
* `volume_litros` só é preenchido quando existe unidade de volume
  (combustíveis); em fertilizantes fica nulo e a conversão aparece em
  `peso_estimado_kg` (valor **derivado**, sinalizado).
* Não há dependência de coordenadas absolutas de um emissor, mas o algoritmo
  assume o **layout DANFE** (colunas na ordem canônica). Em caso de dúvida, o
  primeiro lugar a olhar é `auditoria.tabela_produtos` (colunas detectadas e
  inferidas, tolerância de linha e itens descartados).

### 4.9 Ruído esperado na primeira migração (`produtos_anteriores`)

Duas notas do lote (`8646.pdf` e `8649.pdf`) tinham, na saída antiga, um
**segundo item falso** ("Granulado" com valores de imposto). Ao migrar, o
registro novo tem 1 item, mas o extrator **não apaga** o item antigo: ele é
guardado em `produtos_anteriores` e sinalizado com o alerta
`campos preservados de extracao anterior: produtos_anteriores`. Isso é de
propósito (não apagar informação sem revisão) e é **auditável e reversível**:

```powershell
# conferir o que ficou guardado
python -c "import json;d=json.load(open('notas_fiscales.json',encoding='utf-8')); \
print([k for k,v in d.items() if v.get('produtos_anteriores')])"
```

Depois de conferir, remova as chaves `produtos_anteriores` e `campos_preservados`
do registro (ou rode `--so-novas` da próxima vez para não mexer no que já está
validado). `8646.pdf`/`8649.pdf` são os únicos casos neste lote.


---

## 5. Testes automatizados: cobertura dos casos exigidos

`python tests/run_tests.py` → **60 testes OK** (0 falhas). Os casos exigidos no
enunciado estão cobertos assim:

| Caso exigido | Teste |
|---|---|
| Chave de 44 dígitos válida e consistente | `test_validar_fiscal.TestChaveComEvidencia.test_chave_valida_e_confirmada` |
| Chave com DV válido mas incompatível | `...test_dv_valido_mas_incompativel_com_a_nota` (chave `212207…` do `8647.pdf`) |
| Chave incompleta / caracteres confundidos | `...test_chave_de_43_digitos_recalcula_dv_com_evidencia`, `...test_chave_de_42_digitos_nao_e_inventada`, `...test_caracteres_confundidos_pelo_ocr` |
| Número de NF separado do rótulo | `test_extrair_notas.TestNotasReais.test_numero_serie_e_data` + `test_validar_fiscal.TestNumeroDaNota` |
| Peso líquido em coluna deslocada | `test_extrair_notas.TestNotasReais.test_pesos` (8649) e `teste_peso_liquido.py::test_pegar_valor_peso` |
| Peso bruto zero / inconsistência | `test_validar_fiscal.TestConsistencias.test_peso_bruto_zero_e_sinalizado` |
| Descrição quebrada em várias linhas | `test_tabela_produtos.TestTabelaSintetica.test_descricao_na_mesma_linha_e_na_linha_seguinte` + `TestTabelaReal` |
| Produto sem código comercial | `...test_produto_sem_codigo_comercial` |
| Nota com vários produtos | `...test_tres_produtos_com_valores_proprios` |
| Impostos perto das quantidades | `...test_banda_de_impostos_em_linha_separada`, `...test_impostos_proximos_da_quantidade_nao_viram_item` |
| OCR misturando vírgulas e pontos | `test_extrair_notas` (8646: `37.0000` → 37,0) e o autoteste de `core/normalizar_numeros.py` |
| Layouts e escalas diferentes | `...test_documento_em_outra_escala` (mesma tabela com todas as coordenadas ×2) |
| Formulações semelhantes, nomes diferentes | `test_classificador...test_produtos_com_formulacoes_semelhantes_e_nomes_diferentes` |
| Registros repetidos entre execuções | `test_extrair_notas.TestDeduplicacao` (idempotência, preservação e histórico) |
| Não criar produtos inexistentes | `TestTabelaReal.test_granulado_nunca_e_produto`, `...test_um_unico_produto_em_todas_as_notas` |
| Produto perdido / coluna sem rótulo | `...test_campos_numericos_de_cada_nota`, `...test_codigo_e_unidade` (8645/8647, com colunas inferidas) |

### 5.1 Relatório de testes (arquivos analisados)

| Arquivo | Itens antes | Itens depois | Campos recuperados / divergências |
|---|---|---|---|
| 8643.pdf | 1 | 1 | chave confirmada, número/série/data, pesos, item completo, classificação |
| 8645.pdf | 1 (descrição fora de ordem) | 1 | descrição na ordem correta; `quantidade` recuperada por coluna inferida |
| 8646.pdf | **2** (1 falso) | 1 | item falso eliminado; valores de imposto no item correto |
| 8647.pdf | 1 | 1 | chave corrigida (DV recalculado + estrutura conferida) |
| 8649.pdf | **2** (1 sem descrição) | 1 | item falso eliminado; `peso_liquido` recuperado; chave ilegível → `parcial` |
| 8662.pdf | 1 | 1 | chave recuperada (apóstrofo = 1) |
| 8694.pdf | 1 | 1 | chave confirmada; transportadora preenchida |
| 8696.pdf | 1 (descrição fora de ordem) | 1 | descrição na ordem correta |

Nenhum arquivo ficou sem informação: sete ficam `completa` e um (`8649.pdf`)
fica `parcial` **porque a chave realmente não é legível no documento** — o que é
a resposta correta, e não um campo preenchido com valor inventado.

### 5.2 Como medir a precisão dos produtos

O critério usado foi: **produtos reais identificados / produtos reais
existentes** e **produtos falsos criados**. Neste lote: 8/8 produtos reais
identificados (100%) e 2 produtos falsos eliminados (0 falsos restantes), com a
descrição completa (incluindo "Granulado") em todos eles.








---

## 6. Rodada de melhorias complementar (chaves, pesos, datas e tabela)

Esta seção documenta a segunda rodada, feita a partir do **relatório de
normalização da varredura completa** (70 PDFs de
`2022/03_NOTAS_FISCAIS`, fertilizantes CALCÁRIO/KCL/MAP + rações + energia).
O relatório apontava **18 valores numéricos em revisão manual**, que se
decomponham em exatamente dois problemas:

| # | Sintoma no relatório | Causa identificada | Correção |
|---|---|---|---|
| 1 | 9 valores `fuera_rango` em `peso_bruto`/`peso_liquido` (ex.: `'48.000.000'`) | o OCR trocou a **vírgula decimal por ponto**: `48.000,000` (48 t) chegou como `48.000.000`, que na regra pt-BR vale 48 000 000 kg — fora do rango e **descartado**. | `normalizar_numeros._interpretar_decimal_final()`: quando o valor fica **fora do rango plausível**, tenta a leitura com o **último separador como decimal**. Nenhum dígito é inventado — só muda a posição do decimal. |
| 2 | 9 valores `no_parseable` em `valor_ipi`/`aliquota` (ex.: `'0,0017,000,00'`) | o OCR **colou as duas últimas células** da linha (VALOR DO IPI `0,00` + ALIQUOTA `17,00`). | `tabela_produtos.recuperar_celulas_fiscais_coladas()`: separa a célula **apenas** quando um único grupo numérico do token é igual à **alíquota implícita do item** (`100 × valor ICMS / base ICMS`) — duas colunas independentes como testemunha. |
| 3 | 61 notas com **0 itens** (CALCÁRIO/KCL) | o cabeçalho da coluna DESCRIÇÃO (`DESCRICAO DOS PRODUTOS E SERVICOS`, 25–35 letras, ainda deformado pelo OCR) estourava o corte de 24 caracteres e a tabela ficava **sem coluna de descrição**; sem descrição, nenhum item é criado. | `classificar_rotulo_coluna()` reconhece a DESCRIÇÃO **pelo prefixo** antes do corte de tamanho (com variantes exatas testadas antes, para `DESCONTO` continuar sendo desconto); `inferir_colunas_por_dados()` ancora a descrição no **token alfabético mais longo** da região quando o rótulo é ilegível. |
| 4 | chave ausente quando o OCR não lê **nenhuma** faixa longa | `_reler_chave()` só era tentado quando já existia uma faixa de 30+ dígitos; sem faixa, abortava antes de reler. | `_reler_chave()` agora ancora a nova leitura ampliada no rótulo **CHAVE DE ACESSO** (e, na falta dele, na faixa superior da página) e só aceita a chave que passa no DV **e** confere com CNPJ/número/série/UF/data. |

### 6.1 Princípio mantido

Nada é adivinhado: a reinterpretação do decimal muda só a vírgula de lugar, a
separação das células fiscais exige a alíquota confirmada por
`valor ICMS / base ICMS`, e a nova leitura da chave continua sendo validada
pelo dígito verificador **e** pela confirmação cruzada dos demais campos. Sem
evidência, o campo permanece nulo e a nota é sinalizada como `parcial`.

### 6.2 Testes acrescentados

`python tests/run_tests.py` → **71 testes OK**. Novos casos:

* `tests/test_normalizar_numeros.py` — convenção pt-BR, recusa de textos com
  várias células e **resgate** de `'48.000.000' → 48000.0` (peso);
* `tests/test_tabela_produtos.py` — `test_cabecalho_descricao_longo_e_deformado`,
  `test_tabela_com_cabecalho_descricao_longo`,
  `test_celula_fiscal_colada_e_recuperada` e
  `test_celula_fiscal_colada_sem_testemunha_nao_e_mexida`.

---

## 7. Rodada 3 — JSON do texto OCR e leitura de XML de NF-e

Esta rodada acrescenta duas saídas independentes ao pipeline, mantendo o JSON
consolidado (`notas_fiscais.json`) e o CSV como estavam.

### 7.1 Qualidade do OCR (o "limite" que estava baixo)

O RapidOCR **não** entrega a página inteira ao modelo: antes de detectar e
reconhecer, ele reduz a imagem para `max_side_len`, cujo padrão no pacote é
**2000 px** (`rapidocr_onnxruntime/config.yaml`). Uma folha A4 a 300 dpi tem
2480 × 3508 px e era reduzida para ~1415 × 2000 px — ou seja, **aumentar a DPI
não trazia ganho**, porque o corte acontecia depois do render.

O pipeline passou a criar o motor com `max_side_len = 4000` (padrão),
preservando o A4 a 300/400 dpi inteiro. Na interface:

| Opção | Padrão | Efeito |
|---|---|---|
| `DPI do OCR` | 300 | resolução do PDF renderizado (150–900) |
| `Limite de resolução do OCR (px)` | **4000** | maior lado entregue ao modelo (1000–8000); 6000+ preserva 600 dpi, com custo de tempo/memória |
| `Confiança mínima do OCR` | 0,50 | descarta leituras abaixo do limiar |
| `Forçar OCR mesmo com texto nativo` | desligado | refaz a leitura por OCR mesmo quando o PDF tem texto embutido (útil para conferir), sem descartar um texto nativo muito maior |

`obter_engine_ocr()` agora recebe esses parâmetros e mantém **um motor por
combinação** (mudar a qualidade nas opções realmente troca a configuração, sem
recriar o modelo a cada arquivo).

Aferição em `8643.pdf` (1 página, 300 dpi, `max_side_len=4000`): 174 itens,
6.003 caracteres, confiança média 0,972 / mínima 0,682, 22,4 s, chave de
acesso lida corretamente — contra 5.938 caracteres no texto armazenado da
execução antiga (2000 px, que também incluía a releitura da faixa da chave).

### 7.2 `ocr_textos.json` — texto do OCR sempre em arquivo externo

Sempre que o processamento lê um PDF, o texto passa a ser registrado em
`ocr_textos.json` (acumulativo entre execuções), com **um registro por
arquivo**:

```json
{
  "gerado_em": "...",
  "atualizado_em": "...",
  "pasta_raiz": "...",
  "configuracao": {"dpi": 300, "max_side_len": 4000, "text_score": 0.5,
                   "forcar_ocr": false, "usar_ocr": true},
  "total_arquivos": 1,
  "arquivos": {
    "8643.pdf": {
      "arquivo": "8643.pdf",
      "caminho_relativo": "8643.pdf",
      "origem_texto": "ocr",
      "dpi": 300,
      "paginas": 1,
      "quantidade_itens": 174,
      "confianca_media": 0.9724,
      "confianca_minima": 0.6822,
      "itens_baixa_confianca": 2,
      "texto": "[p1 y=108 x=2205] NF-e\n...",
      "texto_por_pagina": [{"pagina": 1, "texto": "..."}],
      "itens": [{"texto": "...", "pagina": 1, "x": 0.0, "y": 0.0,
                 "x0": 0.0, "x1": 0.0, "y0": 0.0, "y1": 0.0,
                 "largura": 0.0, "altura": 0.0, "conf": 0.99,
                 "x_rel": 0.0, "y_rel": 0.0}],
      "diagnostico": {},
      "hash_arquivo": "...",
      "gerado_em": "..."
    }
  }
}
```

O JSON principal fica **enxuto**: o campo `texto_ocr` só é gravado nele se a
opção *"Salvar 'texto_ocr' também no JSON principal"* estiver marcada. A coluna
`texto_ocr` do CSV continua funcionando: quando o campo não existe no JSON, o
texto é buscado no `ocr_textos.json` (o `core/generar_csv.py` também aceita
`--texto-ocr-json` para uso fora da interface).

### 7.3 XML de NF-e — `notas_fiscais_xml.json`

O pipeline agora procura `*.xml` na pasta/subpastas (opção *"Processar XML de
NF-e"*, ligada por padrão) e interpreta `nfeProc`, `NFe` e `infNFe`, com ou sem
namespace:

* chave pelo atributo `Id` do `<infNFe>` (ou `protNFe/infProt/chNFe`),
  `chave_valida` pelo DV; a conferência cruzada fica em `chave_confirmacao`;
* cabeçalho (ide), emitente, destinatário, transportadora, volumes (pesos
  somados), totais, pagamentos e informações adicionais;
* produtos no **mesmo formato do PDF** (`codigo`, `descricao`, `ncm`, `cfop`,
  `origem_cst`, `unidade`, `quantidade`, `valor_unitario`, `valor_total`,
  `bc_icms`, `valor_icms`, `valor_ipi`, `aliquota`, `lote`, `registro_mapa`,
  classificação do insumo...), permitindo que o CSV seja gerado igual;
* `origem_texto = "xml"`, `paginas = null` e `fonte_dados = "xml"`.

Além de entrar no consolidado, cada nota gera uma entrada no arquivo
**exclusivo de XML** (`notas_fiscais_xml.json`), que guarda a árvore completa
do documento (`ide`, `emit`, `dest`, `itens`, `total`, `transp`, `cobr`, `pag`,
`infAdic`, `infNFeSupl`, `protNFe`, blocos eventuais):

```json
{
  "gerado_em": "...",
  "pasta_raiz": "...",
  "fonte": "XML da NF-e",
  "quantidade_notas": 3,
  "falhas": [],
  "notas": {
    "35211246677860000408550020001491041071939416": {
      "arquivo": "...xml", "chave_de_acesso": "...", "produtos": [],
      "auditoria": {}, "xml": {"ide": {}, "itens": [], "total": {}}
    }
  }
}
```

Regra de precedência: quando PDF e XML descrevem a **mesma chave**, o XML
prevalece (fonte oficial) e os campos que só existem no PDF (como
`texto_ocr`) são preservados por `mesclar_com_xml`.

### 7.4 Interface e linha de comando

* novas opções no painel: XML, JSON externo do OCR, `texto_ocr` no JSON
  principal, forçar OCR, limite de resolução e confiança mínima;
* estado da pasta mostra XMLs encontrados e o tamanho do `ocr_textos.json`;
* duas abas novas — **Texto OCR** e **XML** — com prévia legível e botão para
  abrir o arquivo completo;
* `extrair_notas.py`: `--max-side-len`, `--text-score`, `--forcar-ocr`,
  `--sem-texto-ocr`;
* `extrair_xml.py` (novo): `python core/extrair_xml.py --raiz PASTA`;
* `generar_csv.py`: `--texto-ocr-json`;
* `reprocessar_notas.py`: `--max-side-len`, `--text-score`, `--sem-xml`
  (e backup também de `notas_fiscais_xml.json` / `ocr_textos.json`).

### 7.5 Testes

`python tests/run_tests.py` → **97 testes OK** (eram 72). Novos:

* `tests/test_extrair_xml.py` — chave/DV, cabeçalho, somas de volumes,
  produto no formato do PDF, bloco `xml` completo, XML sem namespace, XML
  inválido e payload do JSON exclusivo;
* `tests/test_texto_ocr.py` — formato do texto, confiança, registro por
  arquivo, persistência acumulativa, formato antigo, arquivo corrompido e
  fallback do CSV para o JSON externo;
* `tests/test_leitura_documento.py` — parâmetros/cache do motor de OCR e o
  novo padrão de `max_side_len`;
* `tests/test_nf_reader.py` — precedência do XML na mesclagem (preservando
  `texto_ocr`) e pipeline de ponta a ponta de uma pasta só com XML.


