# -*- coding: utf-8 -*-
"""Testes da leitura de XML de NF-e (core/extrair_xml.py)."""

import json
import tempfile
import unittest
from pathlib import Path

from core.extrair_xml import montar_documento_xml, processar_xml, salvar_json_xml
from core.validar_fiscal import dv_mod11

CNPJ_EMITENTE = "46677860000408"
CNPJ_DESTINO = "11373901000145"
NUMERO = "149104"
SERIE = "2"
CNF = "07193941"

BASE43 = ("35" "2112" + CNPJ_EMITENTE + "55" + "002" +
          NUMERO.zfill(9) + "1" + CNF)
CHAVE = BASE43 + dv_mod11(BASE43)

XML_MODELO = """<?xml version="1.0" encoding="utf-8"?>
<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">
 <NFe><infNFe versao="4.00" Id="NFe{chave}">
  <ide>
   <cUF>35</cUF><natOp>VENDA DE MERCADORIA</natOp><mod>55</mod>
   <serie>{serie}</serie><nNF>{numero}</nNF>
   <dhEmi>2021-12-02T07:45:31-03:00</dhEmi>
   <dhSaiEnt>2021-12-02T07:46:09-03:00</dhSaiEnt>
   <tpNF>1</tpNF><tpAmb>1</tpAmb><finNFe>1</finNFe>
  </ide>
  <emit>
   <CNPJ>{cnpj}</CNPJ><xNome>EMITENTE TESTE LTDA</xNome>
   <xFant>EMITENTE</xFant><IE>251090514110</IE>
   <enderEmit>
    <xLgr>RUA JAIR GOMES</xLgr><nro>170</nro>
    <xBairro>JARDIM CRUZEIRO</xBairro><xMun>Capao Bonito</xMun>
    <UF>SP</UF><CEP>18305450</CEP><xPais>BRASIL</xPais>
    <fone>1535438110</fone>
   </enderEmit>
  </emit>
  <dest>
   <CNPJ>{cnpj_dest}</CNPJ><xNome>DESTINATARIO TESTE SA</xNome>
   <enderDest>
    <xLgr>EST DO PIRAI</xLgr><nro>SN</nro><xBairro>CAMPOS</xBairro>
    <xMun>Itu</xMun><UF>SP</UF><CEP>13305400</CEP>
    <xPais>BRASIL</xPais><fone>11976239664</fone>
   </enderDest>
   <IE>387205190116</IE>
  </dest>
  <det nItem="1">
   <prod>
    <cProd>P015</cProd>
    <xProd>FOSFATO MONOAMONICO MAP 11-52-00 GRANULADO</xProd>
    <NCM>31054000</NCM><CFOP>5102</CFOP>
    <uCom>TON</uCom><qCom>37.0000</qCom><vUnCom>5821.0919</vUnCom>
    <vProd>215380.40</vProd>
    <uTrib>KG</uTrib><qTrib>37000.0000</qTrib><vUnTrib>5.8210919</vUnTrib>
   </prod>
   <imposto>
    <vTotTrib>100.00</vTotTrib>
    <ICMS><ICMS00>
     <orig>0</orig><CST>00</CST><vBC>215380.40</vBC>
     <pICMS>18.0000</pICMS><vICMS>38768.47</vICMS>
    </ICMS00></ICMS>
    <IPI><IPITrib>
     <CST>50</CST><vBC>215380.40</vBC><pIPI>5.0000</pIPI>
     <vIPI>10769.02</vIPI>
    </IPITrib></IPI>
    <PIS><PISAliq>
     <CST>01</CST><vBC>215380.40</vBC><pPIS>1.6500</pPIS>
     <vPIS>3553.78</vPIS>
    </PISAliq></PIS>
    <COFINS><COFINSAliq>
     <CST>01</CST><vBC>215380.40</vBC><pCOFINS>7.6000</pCOFINS>
     <vCOFINS>16368.91</vCOFINS>
    </COFINSAliq></COFINS>
   </imposto>
   <infAdProd>LOTE: ABC123 REG MAPA: 12345</infAdProd>
  </det>
  <total><ICMSTot>
   <vBC>215380.40</vBC><vICMS>38768.47</vICMS><vProd>215380.40</vProd>
   <vIPI>10769.02</vIPI><vPIS>3553.78</vPIS><vCOFINS>16368.91</vCOFINS>
   <vNF>215380.40</vNF><vTotTrib>100.00</vTotTrib>
  </ICMSTot></total>
  <transp>
   <modFrete>1</modFrete>
   <transporta>
    <CNPJ>10280806000134</CNPJ><xNome>TRANSPORTES TESTE LTDA</xNome>
    <IE>110042490114</IE><xEnder>RODOVIA BR-364</xEnder>
    <xMun>Alto Garcas</xMun><UF>MT</UF>
   </transporta>
   <vol><qVol>1</qVol><esp>BIG BAG</esp>
        <pesoL>37000.000</pesoL><pesoB>37050.000</pesoB></vol>
   <vol><qVol>2</qVol><esp>BIG BAG</esp>
        <pesoL>100.000</pesoL><pesoB>100.000</pesoB></vol>
  </transp>
  <pag><detPag><tPag>15</tPag><vPag>215380.40</vPag></detPag></pag>
  <infAdic><infCpl>OBSERVACAO COMPLEMENTAR TESTE</infCpl></infAdic>
 </infNFe></NFe>
 <protNFe versao="4.00"><infProt>
  <tpAmb>1</tpAmb><chNFe>{chave}</chNFe>
  <dhRecbto>2021-12-02T07:48:39-03:00</dhRecbto>
  <nProt>135211451724726</nProt><cStat>100</cStat>
  <xMotivo>Autorizado o uso da NF-e</xMotivo>
 </infProt></protNFe>
</nfeProc>
"""


def xml_padrao() -> str:
    return XML_MODELO.format(
        chave=CHAVE, serie=SERIE, numero=NUMERO,
        cnpj=CNPJ_EMITENTE, cnpj_dest=CNPJ_DESTINO,
    )


class TestExtrairXml(unittest.TestCase):
    def _processar(self, conteudo=None):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            caminho = raiz / "nota.xml"
            caminho.write_text(conteudo or xml_padrao(), encoding="utf-8")
            return processar_xml(caminho, raiz)

    def test_chave_dv_e_registro(self):
        info, chave, valida, motivo, revisao = self._processar()
        self.assertIsNotNone(info)
        self.assertEqual(chave, CHAVE)
        self.assertTrue(valida)
        self.assertIsNone(motivo)
        self.assertEqual(revisao, [])
        self.assertEqual(info["chave_de_acesso"], CHAVE)
        self.assertTrue(info["chave_valida"])
        self.assertEqual(info["origem_texto"], "xml")
        self.assertEqual(info["fonte_dados"], "xml")
        self.assertEqual(info["numero_nota"], NUMERO)
        self.assertEqual(info["serie"], SERIE)
        self.assertEqual(info["data_emissao"], "02/12/2021")
        self.assertEqual(info["hora_entrada_saida"], "07:46:09")
        self.assertEqual(info["status_extracao"], "completa")
        self.assertTrue(info["chave_confirmacao"]["valida"])

    def test_cabecalho_e_partes(self):
        info, *_ = self._processar()
        self.assertEqual(info["valor_da_nota"], 215380.4)
        self.assertEqual(info["valor_total_dos_produtos"], 215380.4)
        self.assertEqual(info["natureza_da_operacao"], "VENDA DE MERCADORIA")
        self.assertEqual(info["protocolo_autorizacao"], "135211451724726")
        self.assertIn("100", info["protocolo_status"])
        self.assertEqual(info["ambiente"], "producao")
        self.assertEqual(info["tipo_operacao"], "saida")

        emitente = info["emitente"]
        self.assertEqual(emitente["cnpj_cpf"], "46.677.860/0004-08")
        self.assertEqual(emitente["razao_social"], "EMITENTE TESTE LTDA")
        self.assertEqual(emitente["uf"], "SP")

        destinatario = info["destinatario"]
        self.assertEqual(destinatario["cnpj_cpf"], "11.373.901/0001-45")
        self.assertEqual(destinatario["nome"], "DESTINATARIO TESTE SA")
        self.assertEqual(destinatario["municipio"], "Itu")

        self.assertEqual(info["transportadora"]["razao_social"],
                         "TRANSPORTES TESTE LTDA")
        self.assertEqual(info["transportadora"]["cnpj_cpf"],
                         "10.280.806/0001-34")

    def test_pesos_somam_todos_os_volumes(self):
        info, *_ = self._processar()
        self.assertEqual(info["peso_liquido"], 37100.0)
        self.assertEqual(info["peso_bruto"], 37150.0)
        self.assertEqual(len(info["volumes"]), 2)
        self.assertEqual(info["volumes"][1]["quantidade"], 2.0)
        self.assertIsNone(info["volume_litros"])

    def test_produto_convertido_para_o_formato_do_pdf(self):
        info, *_ = self._processar()
        self.assertEqual(len(info["produtos"]), 1)
        produto = info["produtos"][0]

        self.assertEqual(produto["codigo"], "P015")
        self.assertEqual(produto["codigo_original"], "P015")
        self.assertEqual(produto["ncm"], "31054000")
        self.assertEqual(produto["cfop"], "5102")
        self.assertEqual(produto["origem_cst"], "0/00")
        self.assertEqual(produto["unidade"], "TON")
        self.assertEqual(produto["quantidade"], 37.0)
        self.assertAlmostEqual(produto["valor_unitario"], 5821.0919)
        self.assertEqual(produto["valor_total"], 215380.4)
        self.assertEqual(produto["bc_icms"], 215380.4)
        self.assertEqual(produto["valor_icms"], 38768.47)
        self.assertEqual(produto["valor_ipi"], 10769.02)
        self.assertEqual(produto["aliquota"], 18.0)
        self.assertEqual(produto["lote"], "ABC123")
        self.assertEqual(produto["registro_mapa"], "12345")
        self.assertTrue(produto["valores_coerentes"])
        self.assertIn("nome_produto_normalizado", produto)
        self.assertIn("categoria", produto)

    def test_bloco_xml_tem_todos_os_dados(self):
        info, *_ = self._processar()
        blocos = info["xml"]
        for nome in ("ide", "emit", "dest", "itens", "total", "transp",
                     "pag", "infAdic", "protNFe"):
            self.assertIn(nome, blocos)
        self.assertEqual(blocos["itens"][0]["@atributos"]["nItem"], "1")
        self.assertEqual(blocos["protNFe"]["infProt"]["cStat"], "100")
        self.assertEqual(blocos["transp"]["vol"][0]["pesoL"], "37000.000")

    def test_auditoria_aponta_a_tag_de_origem(self):
        info, *_ = self._processar()
        auditoria = info["auditoria"]
        for campo in ("chave_de_acesso", "numero_nota", "serie",
                      "valor_da_nota", "peso_bruto", "peso_liquido"):
            self.assertIn(campo, auditoria)
        self.assertIn("vNF", auditoria["valor_da_nota"]["metodo"])
        self.assertEqual(auditoria["produtos"][0]["codigo"], "P015")

    def test_xml_sem_namespace(self):
        conteudo = xml_padrao().replace(
            ' xmlns="http://www.portalfiscal.inf.br/nfe"', "")
        info, chave, valida, motivo, _ = self._processar(conteudo)
        self.assertIsNotNone(info)
        self.assertEqual(chave, CHAVE)
        self.assertTrue(valida)
        self.assertIsNone(motivo)
        self.assertEqual(info["valor_da_nota"], 215380.4)

    def test_xml_invalido_nao_quebra_o_pipeline(self):
        info, chave, valida, motivo, revisao = self._processar(
            "<nfeProc><NFe><semInfNFe/></NFe></nfeProc>")
        self.assertIsNone(info)
        self.assertIsNone(chave)
        self.assertFalse(valida)
        self.assertIn("infNFe", motivo)
        self.assertEqual(revisao, [])

    def test_json_exclusivo_de_xml(self):
        info, chave, *_ = self._processar()
        notas = {chave: info}
        documento = montar_documento_xml(
            notas, pasta_raiz="C:/notas",
            falhas=[{"arquivo": "x.xml", "motivo": "teste"}],
        )
        self.assertEqual(documento["quantidade_notas"], 1)
        self.assertEqual(documento["fonte"], "XML da NF-e")
        self.assertEqual(documento["pasta_raiz"], "C:/notas")
        self.assertEqual(len(documento["falhas"]), 1)
        self.assertIn(chave, documento["notas"])
        self.assertIn("xml", documento["notas"][chave])

        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "notas_fiscais_xml.json"
            salvar_json_xml(notas, destino, Path(tmp))
            lido = json.loads(destino.read_text(encoding="utf-8"))
            self.assertEqual(lido["quantidade_notas"], 1)
            self.assertEqual(lido["notas"][chave]["chave_de_acesso"], CHAVE)


if __name__ == "__main__":
    unittest.main()
