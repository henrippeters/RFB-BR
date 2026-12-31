"""Resumo de ciclos agendados e pendências. Sem promoção automática do acervo."""
import datetime as dt
import json
import os
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo('America/Sao_Paulo')
JOBS = ('indice.yml', 'temporal.yml', 'vigencia-296.yml')

def check(runs, today):
    reports = []
    for delta in range(4):
        day = today - dt.timedelta(days=delta)
        states = {}
        for job in JOBS:
            group = [r for r in runs if r['event']=='schedule' and r['path'].endswith('/'+job)
                     and dt.datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).astimezone(TZ).date()==day]
            states[job] = [r.get('conclusion') or r['status'] for r in group]
        reports.append((day, states, all(v and set(v)=={'success'} for v in states.values())))
    return reports

def alertas(reports, today, index, coverage, integrity, refs):
    avisos = []
    # Apenas dias encerrados contam para estabilidade. Falhas atuais são imediatas.
    if not all(ok for _, _, ok in reports[1:]):
        avisos.append('Ainda não há três dias completos de execuções agendadas sem falhas.')
    for job, estados in reports[0][1].items():
        if any(x in ('failure','cancelled','timed_out','action_required') for x in estados):
            avisos.append('Execução agendada interrompida hoje: '+job)
    for label, value in [('índice',index['consulta']),('temporal',coverage['data_corte'])]:
        if (today-dt.date.fromisoformat(value)).days not in (0,1):
            avisos.append('Corte fora da janela de hoje ou ontem: '+label)
    if index['consulta'] != coverage['data_corte']:
        avisos.append('Cortes diferentes. Reconciliar antes de comparar as contagens.')
    if len({index['registros_unicos'], index['total_consulta'], coverage['total'],integrity['atos_indexados']}) != 1:
        avisos.append('Totais divergentes entre índice, integridade e cobertura temporal.')
    if coverage['resultados_reconsulta'].get('original_exclusivo_confirmado',0) != coverage['excecoes']:
        avisos.append('Exceções de versão exigem verificação.')
    if len({x['id'] for x in refs['fichas']}) != integrity['fichas_remissivas_no_lote_202']:
        avisos.append('Cobertura de remissões incompleta.')
    return avisos

def fetch(path):
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}"
    req = urllib.request.Request(url, headers={'Authorization':'Bearer '+os.environ['GH_TOKEN']})
    with urllib.request.urlopen(req,timeout=40) as response:
        return json.load(response)

def age(now, stamp):
    return int((now-dt.datetime.fromisoformat(stamp.replace('Z','+00:00'))).total_seconds()//60)

def active(rows, now, published):
    notes, warnings = [], []
    elapsed = age(now, published)
    notes.append(f"Última alteração da cobertura temporal em {published} · {elapsed} min")
    if elapsed > 36*60:
        warnings.append('Cobertura temporal sem nova publicação há mais de 36 horas.')
    for r in rows:
        job = r['path'].split('/')[-1]
        if job not in JOBS+('dispositivos.yml',) or r['status']=='completed':
            continue
        running = r['status']=='in_progress'
        start = (r.get('run_started_at') if running else None) or r['created_at']
        minutes = age(now, start)
        note = f"{job} #{r['id']} · {r['event']} · {r['status']} · {minutes} min"
        notes.append(note)
        if minutes >= (120 if running else 60):
            warnings.append('Verificar duração ou fila de '+note)
    return notes, warnings

def reconciliar(rows, base, corte):
    docs = {r['id']:r for r in base}
    vistos, confirmados, bloqueados, novos = set(), [], [], []
    for row in rows:
        i = row['id']
        ref = docs.get(i)
        if i in vistos:
            raise ValueError('Pendência duplicada '+str(i))
        vistos.add(i)
        if (not ref or row['consulta'] != corte or row['situacao'] != 'marcador_divergente_entre_coletas'
            or str(row['indice']) != ref['indice'] or row['ficha'] is not ref['ficha_original']):
            novos.append(i)
        elif ref['decisao']=='revogacao_documentada' and ref['data_comando'] and ref['data_comando'] <= corte and ref['paginas_sha256']:
            confirmados.append(i)
        else:
            bloqueados.append(i)
    return confirmados, bloqueados, novos, sorted(set(docs)-vistos)

def main():
    def read(path):
        return json.loads(Path(path).read_bytes())
    runs = []
    for page in range(1, 5):
        rows = fetch(f'actions/runs?event=schedule&per_page=100&page={page}')['workflow_runs']
        runs.extend(rows)
        if len(rows)<100:
            break
    today = dt.datetime.now(TZ).date()
    reports = check(runs, today)
    integrity = read('auditoria/temporal/integridade.json')
    coverage = read('auditoria/temporal/cobertura.json')
    index = read('cobertura.json')
    refs = read('auditoria/temporal/remissoes.json')
    pending = set(integrity['pendentes_inteiro_teor'])
    external = read('auditoria/2026-12-21/excecoes-externas.json')['fichas']
    known = {r['id'] for r in external}
    equivalencias = read('auditoria/efeitos/prioridade-orgao-2026-12-22.json')['destinos']
    issues, prioridades = [], []
    for x in refs['fichas']:
        if x['resultado'] in ('original_confirmado','hash_local_coincidente'):
            continue
        if x['resultado']=='somente_prioridade_orgao':
            prioridades.append(x['id'])
            continue
        par = equivalencias.get(str(x['destino']))
        if (x['resultado']=='revisar_destino' and par and
            x.get('sha256_original_esperado') == par['anterior'] and
            x.get('sha256_reconsulta') == par['atual']):
            prioridades.append(x['id'])
        else:
            issues.append(x['id'])
    lines = ['## RFB-BR · ciclos por data de início em Brasília', 'Apenas agendamentos. Hoje é parcial.','']
    for day, states, ok in reports:
        lines.append(f"- {day} · "+' / '.join(job+' '+(', '.join(v) or 'sem execução') for job,v in states.items()))
    avisos = alertas(reports, today, index, coverage, integrity, refs)
    rows = read('auditoria/temporal/pendencias-cadastrais.json')
    base = read('auditoria/efeitos/reconciliacao-26.json')['fichas']
    ok_ids, incertos, novos, ausentes = reconciliar(rows, base, coverage['data_corte'])
    links = [r['id'] for r in base if r['id'] in incertos and
             r.get('vinculo_sijut',{}).get('resultado') == 'remissao_reciproca_confirmada']
    lines.append(f"Remissões recíprocas documentadas entre os pendentes {len(links)}/{len(incertos)}")
    lines += [f"Conflitos cadastrais brutos {len(rows)} · revogações documentadas {len(ok_ids)}",
              f"Identidade histórica pendente, sem termo final inferido {incertos}"]
    if novos or ausentes or len(rows) != coverage['cobertura_cadastral'].get('marcador_divergente_entre_coletas',0):
        avisos.append(f'Rever alterações cadastrais. Novas ou divergentes {novos} e ausentes {ausentes}.')
    latest = fetch('commits?sha=main&path=auditoria/temporal/cobertura.json&per_page=1')
    live = fetch('actions/runs?branch=main&per_page=100')['workflow_runs']
    notes, warnings = active(live, dt.datetime.now(TZ), latest[0]['commit']['committer']['date'])
    lines += ['', '### Publicação e execuções abertas entre as últimas 100 da principal', '']
    lines.extend('- '+note for note in notes)
    avisos.extend(warnings)
    for aviso in avisos:
        print('::warning::'+aviso)
        lines.append('- '+aviso)
    lines += ['',f"Três dias anteriores completos e sem falhas: {all(r[2] for r in reports[1:])}",
              f"Índice {index['consulta']} · corte temporal {coverage['data_corte']} · diferença {index['diferenca']}",
              f"Exceções de versão: {coverage['resultados_reconsulta']}",
              f"Remissões com mudança exclusiva da prioridade do órgão comprovada por par de hashes: {len(prioridades)}",
              f"Remissões para revisão: {issues}",
              f"Erros de integridade: {len(integrity['erros'])}",
              f"Novas lacunas: {sorted(pending-known)}",
              f"Saíram da lista de pendências e exigem comprovação: {sorted(known-pending)}"]
    for dep in sorted({r['dependencia'] for r in external}):
        lines.append(f"- {dep} · {sorted(r['id'] for r in external if r['dependencia']==dep and r['id'] in pending)}")
    lines.append('Cobertura técnica não certifica efeitos jurídicos. Verificar os vínculos históricos e dispositivos em aberto.')
    result = '\n'.join(lines)
    print(result)
    Path(os.environ['GITHUB_STEP_SUMMARY']).write_text(result+'\n',encoding='utf8')
    if pending-known or issues or integrity['erros'] or index['diferenca'] or coverage['resultados_reconsulta'].get('sem_resposta_util') or index['consulta']!=coverage['data_corte']:
        print('::warning::Há divergências ou consultas pendentes. Consulte o resumo do ciclo.')

if __name__ == '__main__':
    main()
