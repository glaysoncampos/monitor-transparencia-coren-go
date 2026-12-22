"""Monitor de evidências públicas do portal Implanta, com recorte por exercício."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import html
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = 'https://coren-go.implanta.net.br/portaltransparencia/'
API = BASE + 'internal-api/'
ROOT = Path(__file__).resolve().parent
DADOS_ABERTOS = 'https://coren-go.implanta.net.br/transparencia/api/'
# Um mês só é cobrado depois deste prazo, contado do seu último dia.
# Critério operacional do monitor, não prazo normativo.
TOLERANCIA_DIAS = 30
MESES = ['JANEIRO', 'FEVEREIRO', 'MARCO', 'ABRIL', 'MAIO', 'JUNHO', 'JULHO',
         'AGOSTO', 'SETEMBRO', 'OUTUBRO', 'NOVEMBRO', 'DEZEMBRO']


def normalizar(texto):
    texto = re.sub(r'<[^>]+>', ' ', html.unescape(str(texto or '')))
    texto = unicodedata.normalize('NFD', texto.upper())
    return ' '.join(''.join(c for c in texto if unicodedata.category(c) != 'Mn').split())


def anos(texto):
    return set(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', str(texto)))


def corresponde(termos, texto):
    texto = normalizar(texto)
    return any(re.search(r'(?<!\w)' + re.escape(normalizar(t)) + r'(?!\w)', texto) for t in termos)


def meses_citados(texto, ano):
    """Números dos meses citados, incluindo intervalos ("julho/2026 a outubro/2026")."""
    texto = ' '.join(re.sub(r'[^A-Z0-9]+', ' ', normalizar(texto)).split())
    nome = '(' + '|'.join(MESES) + ')'
    sufixo = r'(?: (?:DE )?((?:19|20)\d{2}))?'
    achados = set()
    for m in re.finditer(r'\b' + nome + sufixo + r'\b', texto):
        if not m[2] or int(m[2]) == ano:
            achados.add(MESES.index(m[1]) + 1)
    for m in re.finditer(r'\b' + nome + sufixo + r' (?:A|ATE) ' + nome + sufixo + r'\b', texto):
        inicio, fim = MESES.index(m[1]) + 1, MESES.index(m[3]) + 1
        if all(not a or int(a) == ano for a in (m[2], m[4])) and inicio <= fim:
            achados.update(range(inicio, fim + 1))
    for m in re.finditer(r'\b(0?[1-9]|1[0-2]) ' + str(ano) + r'\b', texto):
        achados.add(int(m[1]))
    return achados


def meses_esperados(ano, hoje):
    """Meses encerrados há pelo menos TOLERANCIA_DIAS."""
    esperados = set()
    for mes in range(1, 13):
        fim = (date(ano, mes, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if fim + timedelta(days=TOLERANCIA_DIAS) <= hoje:
            esperados.add(mes)
    return esperados


def hoje_brasilia():
    return datetime.now(ZoneInfo('America/Sao_Paulo')).date()


def ano_referencia(hoje=None):
    """Em janeiro o painel ainda fecha o exercício anterior; vira em 1º de fevereiro."""
    hoje = hoje or hoje_brasilia()
    return hoje.year - 1 if hoje.month == 1 else hoje.year


def aguardando_publicacao(prazo, regra, ano, hoje):
    """Verdadeiro enquanto o primeiro documento do exercício ainda não é cobrado pelo monitor."""
    if regra == 'exercicio_anterior':
        return hoje <= date(ano, 3, 31)
    fim = {'Trimestral': date(ano, 3, 31), 'Semestral': date(ano, 6, 30)}.get(prazo, date(ano, 1, 31))
    return hoje < fim + timedelta(days=TOLERANCIA_DIAS)


def baixar_json(url):
    req = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'CorenGO-MonitorTransparencia/2.0'})
    with urlopen(req, timeout=45) as resposta:
        return json.loads(resposta.read().decode('utf-8-sig'))


def get_json(caminho):
    envelope = baixar_json(API + caminho)
    if not isinstance(envelope, dict) or 'data' not in envelope or envelope.get('status', {}).get('success') is not True:
        raise ValueError('Resposta inesperada da API pública; coleta não validada.')
    return envelope['data']


def percorrer_menu(itens, ano, caminho=()):
    """Mantém pais navegáveis e filhos; elimina ramos exclusivos de outros anos."""
    for item in itens:
        label = str(item.get('label', '')).strip()
        encontrados = anos(label)
        # Intervalos, como PPA 2025-2027, também podem abranger o exercício.
        intervalo = re.search(r'((?:19|20)\d{2})\s*[-–/]\s*((?:19|20)\d{2})', label)
        vigente = intervalo and int(intervalo[1]) <= ano <= int(intervalo[2])
        if encontrados and str(ano) not in encontrados and not vigente:
            continue
        atual = caminho + (label,)
        url = item.get('url') or ''
        if url and url != '#':
            yield {'caminho': list(atual), 'url_original': url, 'descricao_menu': item.get('description') or ''}
        yield from percorrer_menu(item.get('children') or [], ano, atual)


ROTAS = {
    'publico/listas': ('listas-arquivos', 'idListaArquivo'),
    'publico/conteudos': ('conteudos', 'idConteudo'),
    'publico/linksexternos': ('links-externos', 'idLinkExterno'),
}
RELATORIOS = {
    'publico/orcamentofinancas': 'orcamento-financas',
    'publico/licitacoescontratos': 'licitacoes-contratos',
    'publico/diversos': 'diversos',
}


def resolver_url(original):
    fragmento = urlsplit(original).fragment
    rota, _, query = fragmento.partition('?')
    params = parse_qs(query)
    tipo, campo = ROTAS.get(rota.lower(), (None, None))
    identificador = params.get('id', [''])[0]
    if tipo and re.fullmatch(r'[0-9a-fA-F-]{36}', identificador):
        filtro = {campo: identificador}
        if tipo == 'listas-arquivos':
            filtro['list'] = 'true'
        return tipo, BASE + tipo + '/' + identificador, tipo + '?' + urlencode(filtro)
    if rota.lower() in RELATORIOS:
        return 'relatorio', BASE + 'relatorios/' + RELATORIOS[rota.lower()] + ('?' + query if query else ''), None
    if original.startswith(('https://', 'http://')):
        return 'externo', original, None
    return 'desconhecido', BASE + '#' + fragmento, None


def links_da_descricao(descricao):
    return [html.unescape(u) for u in re.findall(r'href="(https?://[^"]+)"', descricao or '')]


def coletar_atalhos():
    """Botões da página inicial: não fazem parte do menu, são ligados na configuração do portal."""
    abertos = {'caminho': ['DADOS ABERTOS', 'Catálogo de Dados Abertos (página inicial)'], 'tipo': 'atalho',
               'url_original': '', 'url': DADOS_ABERTOS + 'dadosabertos', 'estado': 'ok', 'registros': []}
    faq = {'caminho': ['PEDIDOS DE INFORMAÇÃO', 'Perguntas Frequentes (página inicial)'], 'tipo': 'atalho',
           'url_original': '', 'url': BASE + 'perguntas-frequentes', 'estado': 'manual', 'registros': [],
           'motivo': 'Atalho ativo na página inicial; o conteúdo requer verificação.'}
    try:
        config = get_json('config')
        if 'habilitarAtalhoDadosAbertos' not in config or 'habilitarAtalhoFAQ' not in config:
            raise ValueError('Configuração dos atalhos em formato inesperado.')
    except Exception as erro:
        motivo = f'{type(erro).__name__}: {erro}'
        return [dict(f, estado='erro', motivo=motivo) for f in (abertos, faq)]
    fontes = []
    if config['habilitarAtalhoDadosAbertos']:
        try:
            consultas = len(baixar_json(DADOS_ABERTOS + 'swagger/docs/v1')['paths'])
            if consultas:
                abertos['registros'] = [{'titulo': f'Catálogo da API de dados abertos: {consultas} consultas listadas (dados não auditados)',
                                         'descricao': '', 'arquivo': '', 'data_upload': ''}]
        except Exception as erro:
            abertos.update(estado='erro', motivo=f'{type(erro).__name__}: {erro}')
        fontes.append(abertos)
    if config['habilitarAtalhoFAQ']:
        fontes.append(faq)
    return fontes


def coletar_fonte(fonte):
    tipo, url, endpoint = resolver_url(fonte['url_original'])
    resultado = dict(fonte, tipo=tipo, url=url, estado='ok', registros=[])
    if not endpoint:
        motivo = ('A página existe, mas exige escolher o período. Abra, selecione os meses e confira.' if tipo == 'relatorio'
                  else 'Relatório interativo ou destino externo: selecionar o exercício e conferir o conteúdo.')
        resultado.update(estado='manual', motivo=motivo)
        return resultado
    try:
        dados = get_json(endpoint)
        if tipo == 'listas-arquivos':
            if not isinstance(dados, list):
                raise ValueError('Formato da lista de arquivos alterado.')
            for item in dados:
                anexo = item.get('anexo') or {}
                if not isinstance(item.get('nome'), str) or not isinstance(anexo, dict):
                    raise ValueError('Registro de arquivo em formato inesperado.')
                resultado['registros'].append({
                    'titulo': item['nome'], 'descricao': item.get('descricao') or '',
                    'arquivo': anexo.get('nome') or '', 'anexo_id': anexo.get('id') or '',
                    'data_upload': item.get('dataUpload') or '',
                })
        elif tipo == 'conteudos':
            if not isinstance(dados, dict) or 'texto' not in dados:
                raise ValueError('Formato do conteúdo alterado.')
            texto = normalizar(dados.get('texto'))
            if texto and not corresponde(['EM CONSTRUCAO', 'EM ATUALIZACAO', 'EM BREVE'], texto):
                resultado['registros'] = [{'titulo': dados.get('titulo') or '', 'descricao': texto, 'arquivo': '', 'data_upload': ''}]
            elif links_da_descricao(fonte.get('descricao_menu')):
                # O portal exibe a descrição do menu acima do texto; nela pode haver link para o SEI.
                destino = links_da_descricao(fonte['descricao_menu'])[0]
                resultado.update(estado='manual', destino=destino,
                                 motivo='A seção remete a sistema externo (' + urlsplit(destino).netloc + '); conferir as publicações no destino.')
            else:
                resultado['motivo'] = 'Conteúdo vazio ou em construção.'
        else:
            if not isinstance(dados, dict) or 'linkExterno' not in dados:
                raise ValueError('Formato do link externo alterado.')
            destino = dados.get('linkExterno') or ''
            resultado.update(estado='manual', motivo='Link cadastrado; conteúdo e exercício do destino requerem verificação.', destino=destino)
    except Exception as erro:
        resultado.update(estado='erro', motivo=f'{type(erro).__name__}: {erro}')
    return resultado


# Informações permanentes não precisam conter o ano no título.
# Sua vigência material ainda depende de revisão humana.
PERMANENTES = {
    'Organograma', 'Competências / Regimento Interno',
    'Endereço / Horário / Prazo para prestação de serviços',
    'Contatos dos empregados', 'Plano de Cargos e Salários / Acordo Coletivo',
    'e-SIC', 'Cartilha da CGU', 'Perguntas Frequentes', 'Catálogo de Dados Abertos / PDA',
}


def permanente(item, termos):
    return item['obrigacao_pdf'] in PERMANENTES or termos in [['PLENARIO'], ['DIRETORIA'], ['LEIS'], ['RESOLUCOES', 'RESOLUCAO']]


def evidencias(fonte, ano, fixo=False, regra=None):
    aceitos, incertos = [], []
    exercicios = {str(ano)}
    if regra == 'exercicio_anterior':
        # Documento anual que só pode ser publicado depois de encerrado o exercício.
        exercicios.add(str(ano - 1))
    ano_ramo = str(ano) in anos(' / '.join(fonte['caminho']))
    for registro in fonte['registros']:
        if fonte['tipo'] == 'listas-arquivos' and not registro.get('anexo_id'):
            incertos.append(registro)
            continue
        # Data de upload NÃO determina o exercício do documento.
        texto = ' '.join(registro.get(k, '') for k in ('titulo', 'descricao', 'arquivo'))
        referencia = anos(texto)
        if fixo or exercicios & referencia or (ano_ramo and not referencia):
            aceitos.append(registro)
        elif not referencia:
            incertos.append(registro)
    return aceitos, incertos


def explicar_ausencia(candidatos, ano):
    if not candidatos:
        return 'Nenhuma seção correspondente foi encontrada no portal para o exercício.'
    registros = [r for f in candidatos for r in f['registros']]
    if not registros:
        return 'A seção existe, mas está vazia ou em construção.'
    return resumir_publicacoes(registros, ano)


def resumir_publicacoes(registros, ano):
    citados = {int(a) for r in registros for a in anos(' '.join(r.get(k, '') for k in ('titulo', 'descricao', 'arquivo')))}
    recentes = [a for a in citados if a <= ano]
    texto = f'A seção existe e tem {len(registros)} publicação(ões), nenhuma do período esperado.'
    return texto + (f' Ano mais recente citado: {max(recentes)}.' if recentes else '')


def avaliar(item, fontes, ano, hoje=None, secoes_anteriores=()):
    hoje = hoje or hoje_brasilia()
    regra = item.get('regra')
    componentes = []
    menus = {normalizar(item['menu'])}
    if item['obrigacao_pdf'] == 'Auxílio Representação':
        menus.add('GESTAO DE PESSOAS')
    if item['obrigacao_pdf'] == 'Relatório Ouvidoria':
        menus.add('RELATORIOS')
    for termos in item['componentes']:
        candidatos = [f for f in fontes if normalizar(f['caminho'][0]) in menus and corresponde(termos, ' / '.join(f['caminho'][1:]))]
        provas, pendencias, erros = [], [], []
        for f in candidatos:
            base = {'caminho': ' > '.join(f['caminho']), 'url': f['url']}
            if f['estado'] != 'ok':
                (erros if f['estado'] == 'erro' else pendencias).append(dict(base, motivo=f['motivo'], destino=f.get('destino', '')))
                continue
            aceitos, incertos = evidencias(f, ano, permanente(item, termos), regra)
            if aceitos:
                provas.append(dict(base, registros=aceitos, permanente=permanente(item, termos)))
            if incertos:
                pendencias.append(dict(base, motivo='Há registros sem exercício identificável ou sem anexo confirmado.'))
        if regra == 'eventual' and not provas:
            for f in candidatos:
                if f['estado'] == 'ok' and f['registros']:
                    pendencias.append({'caminho': ' > '.join(f['caminho']), 'url': f['url'],
                                       'motivo': resumir_publicacoes(f['registros'], ano) + ' Publicação eventual: conferir se houve documento novo.'})
        if provas:
            status = 'localizado'
        elif erros:
            status = 'erro'
        elif pendencias:
            status = 'manual'
        elif (not permanente(item, termos) and aguardando_publicacao(item.get('prazo'), regra, ano, hoje)
              and any(normalizar(c[0]) in menus and corresponde(termos, ' / '.join(c[1:])) for c in secoes_anteriores)):
            # Só para seções que já existiam no exercício anterior; as demais seguem como não identificadas.
            status = 'aguardando'
        else:
            status = 'nao_identificado'
        faltantes = []
        if item.get('prazo') == 'Mensal' and provas and not permanente(item, termos):
            citados = set()
            for r in (r for p in provas for r in p['registros']):
                citados |= meses_citados(r['titulo'] + ' ' + r.get('descricao', ''), ano) or meses_citados(r.get('arquivo', ''), ano)
            # Sem nenhum mês reconhecível nos títulos, não há base para apontar lacunas.
            if citados:
                faltantes = sorted(meses_esperados(ano, hoje) - citados)
        componentes.append({'termos': termos, 'status': status, 'evidencias': provas, 'pendencias': pendencias, 'erros': erros,
                            'meses_faltantes': faltantes,
                            'ausencia': explicar_ausencia(candidatos, ano) if status == 'nao_identificado' else '',
                            'fontes_consultadas': [f['url'] for f in candidatos]})
    estados = [c['status'] for c in componentes]
    if all(e == 'localizado' for e in estados):
        status = 'localizado'
    elif 'localizado' in estados:
        status = 'parcial'
    elif 'erro' in estados:
        status = 'erro'
    elif 'manual' in estados:
        status = 'manual'
    elif 'aguardando' in estados:
        status = 'aguardando'
    else:
        status = 'nao_identificado'
    return dict(item, status=status, componentes=componentes)


def executar(ano=None, hoje=None):
    hoje = hoje or hoje_brasilia()
    ano = ano or ano_referencia(hoje)
    itens = get_json('menu')
    if not isinstance(itens, list) or len(itens) < 5 or not any(normalizar(x.get('label')) == 'INSTITUCIONAL' for x in itens):
        raise ValueError('Menu incompleto ou em formato inesperado. Resultado anterior preservado.')
    fontes = list(percorrer_menu(itens, ano))
    if len(fontes) < 20:
        raise ValueError('Menu sem seções suficientes. Resultado anterior preservado.')
    secoes_anteriores = [f['caminho'] for f in percorrer_menu(itens, ano - 1)]
    # Consulta cada URL uma vez, preservando todos os caminhos em que ela aparece.
    # A descrição entra na chave: seções com a mesma URL podem ter textos diferentes.
    unicos = {(f['url_original'], f['descricao_menu']): f for f in fontes}
    with ThreadPoolExecutor(max_workers=4) as pool:
        dados = dict(zip(unicos, pool.map(coletar_fonte, unicos.values())))
    coletadas = [dict(dados[f['url_original'], f['descricao_menu']], caminho=f['caminho']) for f in fontes]
    acessiveis = [f for f in coletadas if f['tipo'] in ('listas-arquivos', 'conteudos', 'links-externos')]
    if not any(f['estado'] != 'erro' for f in acessiveis):
        raise ValueError('Todas as consultas falharam. Resultado anterior preservado.')
    coletadas += coletar_atalhos()
    obrigacoes = json.loads((ROOT / 'obrigacoes.json').read_text(encoding='utf-8'))
    return {
        'ano': ano, 'verificado_em': datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat(),
        'portal': BASE + '#publico/inicio', 'fontes': coletadas,
        'resultados': [avaliar(item, coletadas, ano, hoje, secoes_anteriores) for item in obrigacoes],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ano', type=int, default=ano_referencia())
    parser.add_argument('--saida', default='resultado.json')
    args = parser.parse_args()
    if not 2000 <= args.ano <= 2100:
        parser.error('Exercício inválido.')
    resultado = executar(args.ano)
    destino = Path(args.saida)
    temporario = destino.with_suffix('.tmp')
    temporario.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding='utf-8')
    temporario.replace(destino)
    print(f'Exercício {args.ano}: {len(resultado["fontes"])} seções consultadas.')


if __name__ == '__main__':
    main()
