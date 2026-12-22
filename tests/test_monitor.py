from datetime import date
import json
import unittest
from unittest.mock import patch
import monitor
from gerar_dashboard import listar_faltas, renderizar


class MonitorTests(unittest.TestCase):
    def fonte(self, titulo='Contratos setembro 2026', caminho=None):
        return {'caminho': caminho or ['LICITAÇÕES', 'Contratos', '2026'], 'tipo':'listas-arquivos', 'url':'https://example.org/lista', 'estado':'ok', 'registros':[{'titulo':titulo, 'arquivo':'arquivo.pdf', 'descricao':'', 'anexo_id':'id', 'data_upload':'05/10/2026'}]}

    def test_upload_2026_nao_valida_documento_2025(self):
        self.assertEqual(monitor.evidencias(self.fonte('Contratos 2025'),2026),([],[]))

    def test_ramo_2026_com_titulo_sem_ano(self):
        aceitos, _ = monitor.evidencias(self.fonte('Contratos setembro'),2026)
        self.assertEqual(len(aceitos),1)

    def test_sem_ano_exige_verificacao(self):
        aceitos, incertos = monitor.evidencias(self.fonte('Contratos setembro',['LICITAÇÕES','Contratos']),2026)
        self.assertFalse(aceitos)
        self.assertEqual(len(incertos),1)

    def test_menu_nao_equivale_a_publicacao(self):
        fonte=self.fonte(); fonte['registros']=[]
        item={'menu':'LICITAÇÕES','obrigacao_pdf':'Contratos','componentes':[['CONTRATOS']]}
        self.assertEqual(monitor.avaliar(item,[fonte],2026)['status'],'nao_identificado')

    def test_falha_nao_vira_ausencia(self):
        fonte=self.fonte();fonte.update(estado='erro',motivo='Timeout')
        item={'menu':'LICITAÇÕES','obrigacao_pdf':'Contratos','componentes':[['CONTRATOS']]}
        self.assertEqual(monitor.avaliar(item,[fonte],2026)['status'],'erro')

    def test_menu_preserva_pai_navegavel_e_filtra_anos(self):
        itens=[{'label':'Portarias','url':'#','children':[
            {'label':'2025','url':'https://example.org/2025'},
            {'label':'2026','url':'https://example.org/2026','children':[{'label':'Julho','url':'https://example.org/julho'}]}]}]
        fontes=list(monitor.percorrer_menu(itens,2026))
        self.assertEqual(len(fontes),2)
        self.assertEqual(fontes[-1]['caminho'],['Portarias','2026','Julho'])

    def test_info_permanente_pode_ter_publicacao_anterior(self):
        aceitos,_=monitor.evidencias(self.fonte('Organograma 2024'),2026,fixo=True)
        self.assertEqual(len(aceitos),1)

    def test_sem_anexo_nao_confirma(self):
        fonte=self.fonte();fonte['registros'][0]['anexo_id']=''
        aceitos,incertos=monitor.evidencias(fonte,2026)
        self.assertFalse(aceitos);self.assertTrue(incertos)

    def test_conteudo_em_construcao(self):
        fonte={'caminho':['INSTITUCIONAL','Prazo'],'url_original':'#publico/Conteudos?id=ea5e9acf-a23a-4a7e-86f9-d63d989c5215'}
        with patch('monitor.get_json',return_value={'titulo':'Prazo','texto':'Em constru&ccedil;&atilde;o!'}):
            self.assertFalse(monitor.coletar_fonte(fonte)['registros'])

    def test_falha_menu_interrompe_coleta(self):
        with patch('monitor.get_json',return_value=[]):
            with self.assertRaises(ValueError):monitor.executar(2026)

    def test_link_externo_nao_valida_documento(self):
        fonte={'caminho':['LICITAÇÕES','Licitações'],'url_original':'#publico/LinksExternos?id=688073f1-3331-4543-90dd-8b162936e38b'}
        with patch('monitor.get_json',return_value={'linkExterno':'https://example.org'}):
            self.assertEqual(monitor.coletar_fonte(fonte)['estado'],'manual')

    def test_html_escapado(self):
        fonte=self.fonte('<script>alert(1)</script> Contratos 2026')
        item={'menu':'LICITAÇÕES','obrigacao_pdf':'Contratos','componentes':[['CONTRATOS']]}
        dados={'ano':2026,'verificado_em':'2026-10-05T17:00:00-03:00','portal':monitor.BASE,'fontes':[fonte],'resultados':[monitor.avaliar(item,[fonte],2026)]}
        html=renderizar(dados)
        self.assertNotIn('<script>alert',html)
        self.assertIn('&lt;script&gt;',html)


    def gestao(self, *titulos):
        fonte=self.fonte(caminho=['PRESTAÇÃO DE CONTAS','Relatório de Gestão'])
        fonte['registros']=[dict(fonte['registros'][0],titulo=t) for t in titulos]
        item={'menu':'PRESTAÇÃO DE CONTAS','obrigacao_pdf':'Relatórios de Gestão','componentes':[['RELATORIO DE GESTAO']],'prazo':'Anual','regra':'exercicio_anterior'}
        return monitor.avaliar(item,[fonte],2026)

    def test_relatorio_de_gestao_do_exercicio_anterior(self):
        r=self.gestao('Relatório de Gestão exercício 2025','Relatório de Gestão ano 2024')
        self.assertEqual(r['status'],'localizado')
        self.assertEqual(len(r['componentes'][0]['evidencias'][0]['registros']),1)

    def test_relatorio_de_gestao_antigo_nao_basta(self):
        r=self.gestao('Relatório de Gestão ano 2024')
        self.assertEqual(r['status'],'nao_identificado')
        self.assertIn('2024',r['componentes'][0]['ausencia'])

    def test_publicacao_eventual_vai_para_conferencia(self):
        fonte=self.fonte('Acórdão TCU 854-2025',['RELATÓRIOS','Controle Externo','TCU'])
        item={'menu':'RELATÓRIOS','obrigacao_pdf':'Controle Externo','componentes':[['TCU']],'prazo':'Anual','regra':'eventual'}
        self.assertEqual(monitor.avaliar(item,[fonte],2026)['status'],'manual')
        fonte['registros']=[]
        self.assertEqual(monitor.avaliar(item,[fonte],2026)['status'],'nao_identificado')

    def test_meses_citados(self):
        self.assertEqual(monitor.meses_citados('Atas Ref: Julho/2026 a Outubro/2026',2026),{7,8,9,10})
        self.assertEqual(monitor.meses_citados('CALENDARIO DE EVENTOS_MARÇO 2026',2026),{3})
        self.assertEqual(monitor.meses_citados('Dezembro 2025',2026),set())
        self.assertEqual(monitor.meses_citados('Relação 09/2026',2026),{9})
        self.assertEqual(monitor.meses_citados('Prestação 1º trimestre 2026',2026),set())

    def test_mes_so_e_cobrado_apos_tolerancia(self):
        self.assertEqual(max(monitor.meses_esperados(2026,date(2026,12,21))),10)
        self.assertEqual(monitor.meses_esperados(2026,date(2026,1,31)),set())
        self.assertEqual(len(monitor.meses_esperados(2025,date(2026,12,21))),12)

    def test_meses_faltantes_apenas_em_obrigacao_mensal(self):
        fonte=self.fonte('Contratos janeiro a março 2026')
        item={'menu':'LICITAÇÕES','obrigacao_pdf':'Contratos','componentes':[['CONTRATOS']],'prazo':'Mensal'}
        hoje=date(2026,6,15)
        self.assertEqual(monitor.avaliar(item,[fonte],2026,hoje)['componentes'][0]['meses_faltantes'],[4])
        item['prazo']='Quando houver'
        self.assertEqual(monitor.avaliar(item,[fonte],2026,hoje)['componentes'][0]['meses_faltantes'],[])

    def test_link_na_descricao_do_menu(self):
        fonte={'caminho':['LEGISLAÇÃO','Portarias','2026','Julho'],'url_original':'#publico/Conteudos?id=9d3af2ee-0e76-4e24-bc78-10d6923c3539',
               'descricao_menu':'<a href="https://sei.example.org/p?a=1&amp;b=2">Portarias</a>'}
        with patch('monitor.get_json',return_value={'titulo':'Portarias','texto':'Em constru&ccedil;&atilde;o!'}):
            r=monitor.coletar_fonte(fonte)
        self.assertEqual((r['estado'],r['destino']),('manual','https://sei.example.org/p?a=1&b=2'))

    def test_atalhos_da_pagina_inicial(self):
        config={'habilitarAtalhoDadosAbertos':True,'habilitarAtalhoFAQ':False}
        with patch('monitor.get_json',return_value=config),patch('monitor.baixar_json',return_value={'paths':{'/a':{}}}):
            fontes=monitor.coletar_atalhos()
        self.assertEqual([f['caminho'][0] for f in fontes],['DADOS ABERTOS'])
        self.assertTrue(fontes[0]['registros'])

    def test_falha_nos_atalhos_nao_vira_ausencia(self):
        with patch('monitor.get_json',side_effect=OSError('fora do ar')):
            self.assertEqual({f['estado'] for f in monitor.coletar_atalhos()},{'erro'})


    def test_exercicio_vira_em_fevereiro(self):
        self.assertEqual(monitor.ano_referencia(date(2026,12,31)),2026)
        self.assertEqual(monitor.ano_referencia(date(2027,1,31)),2026)
        self.assertEqual(monitor.ano_referencia(date(2027,2,1)),2027)

    def test_inicio_do_ano_aguarda_apenas_secao_que_ja_existia(self):
        item={'menu':'VIAGENS','obrigacao_pdf':'Diárias','componentes':[['DIARIAS']],'prazo':'Mensal'}
        antes=[['VIAGENS','Diárias','2026']]
        status=lambda hoje,secoes: monitor.avaliar(item,[],2027,hoje,secoes)['status']
        self.assertEqual(status(date(2027,2,1),antes),'aguardando')
        self.assertEqual(status(date(2027,3,2),antes),'nao_identificado')
        self.assertEqual(status(date(2027,2,1),[]),'nao_identificado')

    def test_relatorio_de_gestao_aguarda_ate_marco(self):
        self.assertTrue(monitor.aguardando_publicacao('Anual','exercicio_anterior',2027,date(2027,3,31)))
        self.assertFalse(monitor.aguardando_publicacao('Anual','exercicio_anterior',2027,date(2027,4,1)))

    def test_painel_exibe_aguardando(self):
        item={'menu':'VIAGENS','obrigacao_pdf':'Diárias','componentes':[['DIARIAS']],'prazo':'Mensal'}
        r=monitor.avaliar(item,[],2027,date(2027,2,1),[['VIAGENS','Diárias']])
        html=renderizar({'ano':2027,'verificado_em':'2027-02-01T08:00:00-03:00','portal':monitor.BASE,'fontes':[],'resultados':[r]})
        self.assertIn('Início do exercício',html)


    def painel(self, **extra):
        item=dict({'menu':'LICITAÇÕES','obrigacao_pdf':'Obras / Aquisições','componentes':[['OBRAS'],['AQUISICOES']],'prazo':'Quando houver'},**extra)
        fonte=self.fonte('Obra setembro 2026',['LICITAÇÕES','Obras'])
        r=monitor.avaliar(item,[fonte],2026,date(2026,12,21))
        return r,renderizar({'ano':2026,'verificado_em':'2026-12-21T17:00:00-03:00','portal':monitor.BASE,'fontes':[fonte],'resultados':[r]})

    def test_lista_apenas_o_componente_que_falta(self):
        r,html=self.painel()
        self.assertEqual([nome for nome,_ in listar_faltas(r)],['AQUISICOES'])
        self.assertIn('data-status="parcial"',html)
        self.assertIn('data-filtro="parcial"',html)

    def test_responsavel_so_aparece_quando_preenchido(self):
        self.assertNotIn('Quem deve enviar: <strong>',self.painel()[1])
        html=self.painel(responsaveis=[{'setor':'Setor <X>','itens':'obras'}])[1]
        self.assertIn('Setor &lt;X&gt;</strong> (obras)',html)
        self.assertIn('Setor sugerido, a confirmar',html)
        confirmado=self.painel(responsaveis=[{'setor':'Obras'}],responsavel_confirmado=True)[1]
        self.assertNotIn('Setor sugerido, a confirmar',confirmado)
        self.assertIn('<option>Obras</option>',confirmado)

    def test_toda_obrigacao_tem_setor(self):
        itens=json.loads((monitor.ROOT/'obrigacoes.json').read_text(encoding='utf-8'))
        self.assertEqual(len(itens),32)
        for item in itens:
            self.assertTrue(item['responsaveis'],item['obrigacao_pdf'])
            self.assertIsInstance(item['responsavel_confirmado'],bool)


    def test_relatorio_com_filtro_explica_como_conferir(self):
        r=monitor.coletar_fonte({'caminho':['FINANCEIRO','Relação de Empenhos'],'url_original':'#publico/OrcamentoFinancas?param=24'})
        self.assertEqual(r['estado'],'manual')
        self.assertIn('exige escolher o período',r['motivo'])


if __name__=='__main__':unittest.main()
