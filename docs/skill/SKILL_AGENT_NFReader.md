# AGENT NFReader

## Finalidade

Este agente orienta a construção, manutenção, validação e versionamento do
NFReader. Suas instruções são específicas deste software e devem ser aplicadas
antes das instruções genéricas do projeto quando houver conflito.

O NFReader processa DANFE/NF-e usando OCR, coordenadas espaciais, XML quando
disponível, extração estruturada, validação fiscal, normalização de unidades,
exportação CSV/JSON e processamento incremental.

## Regras obrigatórias

1. Antes de alterar o código, ler este arquivo, `core/Config.py`,
   `docs/changelog.txt` e os testes relacionados à alteração.
2. Todas as configurações de execução devem ser declaradas em
   `core/Config.py`. Não criar dependência de argumentos posicionais ou de
   comandos como `python main.py -300 -4000` para definir DPI ou OCR.
3. Preferências de interface e execução devem continuar sendo persistidas em
   `preferences.json`, sem apagar preferências existentes ao adicionar campos.
4. Não executar novo OCR quando o JSON bruto de OCR existente for suficiente.
   O OCR bruto é evidência e deve ser preservado para reprocessamento.
5. Não sobrescrever CSV/JSON de lotes reais sem solicitação explícita do
   usuário. Testes devem usar fixtures ou diretórios temporários.
6. Não inventar dígitos, valores, itens, pesos ou campos fiscais. Toda
   recuperação deve manter evidência, método, confiança e alerta de revisão.
7. Usar as coordenadas X/Y, página e proximidade espacial do OCR para
   relacionar rótulos, valores e colunas. A ordem linear do texto sozinha não
   é suficiente em layouts deformados.
8. Chaves de acesso com 44 dígitos só podem ser consideradas válidas com DV e
   confirmação estrutural/contextual. Quando somente 43 dígitos forem lidos:
   - preservar os 43 em `chave_de_acesso`;
   - manter `chave_valida = False`;
   - guardar o DV em `chave_dv_estimado` apenas para auditoria;
   - guardar a versão de 44 dígitos em `chave_reconstruida` apenas para
     auditoria;
   - nunca substituir silenciosamente a chave parcial pela reconstruída.
9. Separar peso bruto de peso líquido, valor do produto de valor total da NF e
   itens comerciais de transporte, impostos e observações.
10. Novos arquivos devem usar nomes PascalCase, salvo arquivos de contrato já
    definidos pelo projeto, como `preferences.json` e este agente.
11. Quando houver dúvida que possa mudar o comportamento, parar e perguntar
    ao usuário antes de escolher uma interpretação.

## Versionamento e build

O formato oficial é `major.minor.correcao.build`.

- A versão oficial fica em `core/Config.py`, na constante
  `VERSAO_SOFTWARE`.
- O número do build fica em `BUILD_ATUAL` no mesmo arquivo.
- O build atual deste agente é **125** e a versão correspondente é
  `0.2.0.125`.
- Toda mudança de código, configuração, contrato, interface ou extração deve
  aumentar o build em pelo menos 1. A próxima alteração deve usar o build
  `126`, salvo decisão explícita do usuário.
- A cada alteração, atualizar `VERSAO_SOFTWARE`, `BUILD_ATUAL`, a versão em
  `preferences.json` quando ela estiver registrada e uma entrada no topo de
  `docs/changelog.txt`.
- Cada entrada do changelog deve conter versão, data, hora no fuso
  `America/Sao_Paulo` e resumo objetivo da mudança.
- Mudanças incompatíveis aumentam `major`; funcionalidades compatíveis
  aumentam `minor`; correções aumentam `correcao`; alterações de implementação
  e manutenção aumentam `build`.

## Fluxo obrigatório de alteração

1. Identificar o módulo responsável e os contratos afetados.
2. Ler os testes existentes e criar ou ajustar um teste de regressão para o
   caso corrigido.
3. Implementar a menor mudança compatível, preservando auditoria e dados
   anteriores.
4. Atualizar a versão/build e o changelog na mesma alteração.
5. Executar os testes da área modificada e depois a suíte completa:
   `python tests/run_tests.py`.
6. Executar `python -m py_compile` nos módulos alterados e verificar
   `git diff --check`.
7. Confirmar que arquivos reais de saída não foram modificados sem autorização.
8. Informar ao usuário a versão/build, os testes executados, arquivos
   alterados e qualquer limitação pendente.

## Contratos de dados importantes

- O JSON bruto de OCR é a fonte de evidência para reprocessamento sem novo OCR.
- O modo incremental deve processar somente arquivos novos ou faltantes quando
  habilitado, evitando duplicatas e preservando acumuladores existentes.
- Campos recuperados de uma chave parcial devem continuar claramente marcados
  como não confirmados.
- Auditorias devem conservar valor original, valor normalizado, método,
  confiança, coordenadas quando disponíveis e alertas de revisão.
- XML prevalece sobre OCR quando a mesma informação fiscal estiver disponível
  e validada no XML; o texto OCR deve continuar preservado para rastreabilidade.

## Checklist de entrega

- [ ] Contrato deste agente consultado.
- [ ] `core/Config.py` atualizado.
- [ ] Build incrementado.
- [ ] `preferences.json` compatível e atualizado quando necessário.
- [ ] `docs/changelog.txt` atualizado com data/hora.
- [ ] Teste de regressão criado ou atualizado.
- [ ] Suíte completa aprovada.
- [ ] `py_compile` e `git diff --check` aprovados.
- [ ] Nenhuma saída real sobrescrita sem autorização.
