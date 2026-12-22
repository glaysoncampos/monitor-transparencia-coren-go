"""Gera painel somente após uma coleta válida; não interpreta stdout."""
import argparse
from collections import Counter
from datetime import datetime
from html import escape
import json
from pathlib import Path
from monitor import MESES, TOLERANCIA_DIAS, ano_referencia, executar, normalizar

STATUS = {
    'localizado': ('Evidência localizada', 'verde'),
    'parcial': ('Parcial', 'amarelo'),
    'nao_identificado': ('Não identificado na coleta', 'vermelho'),
    'manual': ('Verificação manual', 'azul'),
    'aguardando': ('Aguardando publicação', 'cinza'),
    'erro': ('Falha de coleta', 'cinza'),
}


def link(url, texto):
    if not url.startswith(('https://', 'http://')):
        return escape(texto)
    return f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(texto)}</a>'


def nomes_meses(numeros):
    return ', '.join(MESES[n - 1].lower().replace('marco', 'março') for n in numeros)


def listar_faltas(item):
    """O que falta ou precisa ser conferido, juntando componentes com a mesma explicação."""
    faltas = {}
    for c in item['componentes']:
        nome = c['termos'][0]
        if c['status'] == 'nao_identificado':
            faltas.setdefault(c.get('ausencia') or 'Nenhuma evidência localizada na coleta.', []).append(nome)
        elif c['status'] == 'aguardando':
            faltas.setdefault('Aguardando a primeira publicação do exercício.', []).append(nome)
        elif c['status'] in ('manual', 'erro'):
            prefixo = 'Conferir manualmente. ' if c['status'] == 'manual' else 'Falha de coleta. '
            motivos = dict.fromkeys(p['motivo'] for p in c['erros'] + c['pendencias'])
            faltas.setdefault(prefixo + ' '.join(motivos), []).append(nome)
        if c.get('meses_faltantes'):
            texto = 'Meses sem documento identificado: ' + nomes_meses(c['meses_faltantes']) + '.'
            if any(p.get('destino') for p in c['pendencias']):
                texto += ' Podem estar no sistema externo indicado nos detalhes.'
            faltas.setdefault(texto, []).append(nome)
    return [(', '.join(nomes), texto) for texto, nomes in faltas.items()]


def cartao(filtro, rotulo, valor, cor=''):
    return (f'<button type="button" class="card" data-filtro="{filtro}" data-rotulo="{escape(rotulo)}" aria-pressed="false">'
            f'<span>{escape(rotulo)}</span><b class="{cor}">{valor}</b></button>')


# Sem JavaScript, a tabela completa continua visível.
SCRIPT = '''<script>
(function(){
  var cartoes=document.querySelectorAll('[data-filtro]'),linhas=document.querySelectorAll('tbody tr'),
      aviso=document.getElementById('filtro-ativo'),limpar=document.getElementById('limpar-filtro'),
      setor=document.getElementById('filtro-setor'),chave='todas',rotulo='';
  function filtrar(){
    var n=0;
    linhas.forEach(function(l){
      var ver=chave==='todas'||(chave==='lacuna'?l.dataset.lacuna==='1':l.dataset.status===chave);
      if(setor.value&&l.dataset.setores.split('|').indexOf(setor.value)<0)ver=false;
      l.hidden=!ver;if(ver)n++;
    });
    cartoes.forEach(function(c){c.setAttribute('aria-pressed',String(c.dataset.filtro===chave));});
    var partes=[chave==='todas'?'':rotulo,setor.value].filter(Boolean);
    aviso.textContent=!partes.length?'Mostrando todas as obrigações. Clique em um cartão acima para filtrar.':'Mostrando '+n+' de '+linhas.length+': '+partes.join(' / ')+'.';
    limpar.hidden=!partes.length;
  }
  cartoes.forEach(function(c){c.addEventListener('click',function(){
    chave=c.dataset.filtro;rotulo=c.dataset.rotulo;filtrar();
    document.getElementById('obrigacoes').scrollIntoView();
  });});
  setor.addEventListener('change',filtrar);
  limpar.addEventListener('click',function(){chave='todas';setor.value='';filtrar();});
  filtrar();
})();
</script>'''


def renderizar(dados):
    contagem = Counter(r['status'] for r in dados['resultados'])
    total = len(dados['resultados'])
    linhas = []
    for item in dados['resultados']:
        detalhes = []
        for componente in item['componentes']:
            rotulo, cor = STATUS[componente['status']]
            trecho = f'<p><strong>{escape(" / ".join(componente["termos"]))}</strong>: <span class="{cor}">{rotulo}</span></p>'
            for prova in componente['evidencias']:
                trecho += '<p>' + link(prova['url'], prova['caminho']) + '</p><ul>'
                for registro in prova['registros']:
                    data = ('; upload: ' + registro['data_upload']) if registro.get('data_upload') else ''
                    trecho += '<li>' + escape(registro['titulo'] + data) + '</li>'
                trecho += '</ul>'
                if prova['permanente']:
                    trecho += '<p class="nota">Informação permanente localizada. Vigência material não validada.</p>'
            for pendencia in componente['pendencias'] + componente['erros']:
                trecho += '<p>' + link(pendencia['url'], pendencia['caminho']) + ': ' + escape(pendencia['motivo']) + '</p>'
                if pendencia.get('destino'):
                    trecho += '<p>' + link(pendencia['destino'], 'Abrir destino externo') + '</p>'
            if componente['status'] == 'aguardando':
                trecho += '<p>Início do exercício: a seção existia no ano anterior e o monitor ainda não cobra o primeiro documento deste.</p>'
            if componente['status'] == 'nao_identificado':
                trecho += '<p>' + escape(componente.get('ausencia') or 'Não foi localizada evidência correspondente no recorte da coleta.') + ' Isso não comprova descumprimento.</p>'
                for url in componente['fontes_consultadas']:
                    trecho += '<p>' + link(url, 'Conferir seção consultada') + '</p>'
            detalhes.append(trecho)
        label, cor = STATUS[item['status']]
        faltas = ''.join(f'<li><strong>{escape(nome)}</strong>: {escape(texto)}</li>' for nome, texto in listar_faltas(item))
        faltas = f'<p><strong>O que falta ou conferir</strong></p><ul>{faltas}</ul>' if faltas else ''
        # Setores: obrigacoes.json, com base no Caderno de Atribuições (Decisão Coren-GO 1.559/2024).
        responsaveis = item.get('responsaveis') or []
        setores = '|'.join(r['setor'] for r in responsaveis)
        setor = '; '.join(f'<strong>{escape(r["setor"])}</strong>' + (f' ({escape(r["itens"])})' if r.get('itens') else '') for r in responsaveis)
        if setor:
            setor = f'<p>Quem deve enviar: {setor}</p>'
            if not item.get('responsavel_confirmado'):
                setor += '<p class="nota">Setor sugerido, a confirmar.</p>'
        lacuna = int(any(c.get('meses_faltantes') for c in item['componentes']))
        linhas.append(f'<tr data-status="{item["status"]}" data-lacuna="{lacuna}" data-setores="{escape(setores, quote=True)}"><td class="{cor}">{label}</td><td><strong>{escape(item["obrigacao_pdf"])}</strong><p class="nota">{escape(item["menu"])}</p>{setor}</td><td>{faltas}<details><summary>Ver componentes e evidências</summary>{"".join(detalhes)}</details></td></tr>')
    nomes_setores = sorted({r['setor'] for item in dados['resultados'] for r in item.get('responsaveis') or []}, key=normalizar)
    opcoes = ''.join(f'<option>{escape(n)}</option>' for n in nomes_setores)
    cards = cartao('todas', 'Obrigações', total)
    for chave, (label, cor) in STATUS.items():
        cards += cartao(chave, label, contagem[chave], cor)
    com_lacuna = sum(any(c.get('meses_faltantes') for c in r['componentes']) for r in dados['resultados'])
    cards += cartao('lacuna', 'Com meses sem documento', com_lacuna, 'amarelo')
    cobertura = f'{100 * contagem["localizado"] / total:.1f}'.replace('.', ',') if total else '0'
    data = datetime.fromisoformat(dados['verificado_em']).strftime('%d/%m/%Y às %H:%M')
    erros = sum(f['estado'] == 'erro' for f in dados['fontes'])
    aviso_erro = f'<p class="vermelho">Coleta incompleta: {erros} seções apresentaram falha. Consulte os detalhes antes de usar os resultados.</p>' if erros else ''
    fontes = ''.join('<li>' + link(f['url'], ' > '.join(f['caminho'])) + ': ' + escape({'ok':'consulta realizada', 'manual':'verificação manual necessária', 'erro':'falha de coleta'}[f['estado']]) + '</li>' for f in dados['fontes'])
    return f'''<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Monitor da Transparência {dados['ano']} | Coren-GO</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;font-family:Arial,sans-serif;background:#f4f7fb;color:#172033;line-height:1.5}}header{{background:#245b9e;color:white;padding:28px 0}}.container{{width:min(1200px,calc(100% - 32px));margin:auto}}h1{{margin:0;font-size:clamp(24px,4vw,36px)}}main{{padding:24px 0}}.aviso,.card,.indice{{padding:20px;border:1px solid #dce5ef;border-radius:14px;background:white}}.aviso{{background:#eef5ff;margin-bottom:20px}}.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}}.card{{font:inherit;color:inherit;text-align:left;cursor:pointer}}.card:hover{{border-color:#245b9e}}.card:focus-visible{{outline:3px solid #245b9e;outline-offset:2px}}.card[aria-pressed=true]{{border-color:#245b9e;box-shadow:inset 0 0 0 2px #245b9e}}#filtro-setor{{font:inherit;padding:6px 10px;border:1px solid #9fb3c8;border-radius:8px;background:white;max-width:100%}}#limpar-filtro{{font:inherit;padding:6px 14px;border:1px solid #245b9e;border-radius:8px;background:white;color:#145ca4;cursor:pointer}}[hidden]{{display:none!important}}.card span{{font-size:13px;color:#55657a;text-transform:uppercase}}.card b{{display:block;font-size:32px}}.verde{{color:#147044}}.amarelo{{color:#8a6200}}.vermelho{{color:#b92335}}.azul{{color:#245b9e}}.cinza,.nota{{color:#596577}}.nota{{font-size:13px}}.indice{{margin-top:20px}}.indice b{{font-size:30px;color:#245b9e}}.tabela{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:white;margin:20px 0}}th,td{{text-align:left;padding:16px;border-bottom:1px solid #e4e7ec;vertical-align:top}}th{{background:#edf2f8}}td:first-child{{min-width:135px}}td:nth-child(2){{min-width:230px}}td:nth-child(3){{width:52%;min-width:250px}}a{{color:#145ca4;overflow-wrap:anywhere}}summary{{cursor:pointer;color:#145ca4;font-weight:bold}}details p{{margin:10px 0}}li{{margin-bottom:6px}}footer{{padding:20px 0;color:#596577}}@media(max-width:600px){{.cards{{grid-template-columns:repeat(2,1fr)}}.card{{padding:14px}}}}@media print{{header{{background:white;color:black}}details> *{{display:block!important}}.tabela{{overflow:visible}}}}
</style></head><body><header><div class="container"><h1>Monitor do Portal da Transparência</h1><p>Coren-GO | Exercício {dados['ano']}</p></div></header>
<main class="container"><div class="aviso"><strong>Escopo da verificação</strong><p>Consulta dos menus e do conteúdo das seções do portal. Documentos periódicos são selecionados pelo exercício {dados['ano']}, identificado no título, na descrição ou no ramo do menu. A data de upload não substitui o exercício. O Relatório de Gestão é aceito também quando se refere ao exercício anterior, pois só é publicado após o encerramento do ano.</p><p>Nas obrigações mensais, o painel aponta os meses sem documento identificado pelo título, a partir de {TOLERANCIA_DIAS} dias após o fim do mês. No início do ano, seções que já existiam ficam como "Aguardando publicação" até o primeiro documento ser cobrado. São critérios operacionais, não prazos normativos. O painel passa ao novo exercício em 1º de fevereiro.</p><p>Informações permanentes são apresentadas separadamente nos detalhes. PDFs não são auditados internamente. Links externos e relatórios interativos sem validação são encaminhados para verificação manual.</p><p>Última coleta: <strong>{data} (Brasília)</strong>. {link(dados['portal'], 'Abrir portal oficial')}</p>{aviso_erro}</div>
<div class="cards">{cards}</div><div class="indice"><span>Cobertura de evidências de todos os componentes</span><br><b>{cobertura}%</b><p>{contagem['localizado']} de {total} obrigações com evidência localizada para todos os componentes. Itens de verificação manual e meses sem documento não são descontados nem somados aqui. Este indicador não certifica conformidade jurídica, conteúdo dos anexos ou cumprimento de prazos.</p></div>
<h2 id="obrigacoes">Obrigações e evidências</h2><p><label for="filtro-setor">Quem deve enviar:</label> <select id="filtro-setor"><option value="">Todos os setores</option>{opcoes}</select></p><p><span id="filtro-ativo" role="status"></span> <button type="button" id="limpar-filtro" hidden>Mostrar todas</button></p><div class="tabela"><table><thead><tr><th>Situação</th><th>Obrigação</th><th>Resultado da coleta</th></tr></thead><tbody>{''.join(linhas)}</tbody></table></div>
<details><summary>Seções consultadas ({len(dados['fontes'])})</summary><ul>{fontes}</ul></details>
<footer>Matriz de 32 obrigações preservada do projeto original. Prazos e base normativa exigem validação da Controladoria. Setores com base no Caderno de Atribuições (Decisão Coren-GO nº 1.559/2024); os marcados como sugeridos não estão expressos no texto. Atualização automática pelo GitHub Actions.</footer></main>{SCRIPT}</body></html>'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ano', type=int, default=ano_referencia())
    parser.add_argument('--dados', help='JSON de uma coleta existente; não consulta a internet.')
    args = parser.parse_args()
    if not 2000 <= args.ano <= 2100:
        parser.error('Exercício inválido.')
    dados = json.loads(Path(args.dados).read_text(encoding='utf-8')) if args.dados else executar(args.ano)
    pagina = renderizar(dados)
    # Nada é sobrescrito se a coleta ou a renderização falhar.
    Path('index.html.tmp').write_text(pagina, encoding='utf-8')
    Path('index.html.tmp').replace('index.html')
    print(f'Painel atualizado: exercício {dados["ano"]}, {len(dados["resultados"])} obrigações.')


if __name__ == '__main__':
    main()
