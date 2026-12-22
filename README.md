# Brasil · Receita Federal

[Buscar por IRPF, IRPJ, reforma do consumo e split payment](TEMAS.md).

Base de pesquisa tributária federal, organizada pelo emissor e pelo tema. Consulte o [catálogo inicial](catalogo.json) para abrir cada fonte. A data de consulta registra quando a referência foi localizada. A vigência e os efeitos devem ser apurados para o período de apuração e o dispositivo pesquisado.

| Área | Abrangência |
|---|---|
| Renda da pessoa física | IRPF, declaração anual, retenções, carnê-leão, ganhos de capital e rendimentos no exterior. Identificar exercício e ano-calendário. |
| Renda da pessoa jurídica | IRPJ e CSLL, lucro real, presumido e arbitrado, apuração, retenções e obrigações acessórias. |
| Reforma do consumo | CBS, IBS, Imposto Seletivo, transição, créditos e split payment. Identificar separadamente União, CGIBS e atos conjuntos. |
| Demais matérias da RFB | Tributos administrados pela Receita, previdência, aduana, arrecadação, cadastro e fiscalização. Cobertura histórica em construção. |
| Orientação administrativa | Soluções de consulta e divergência, pareceres, atos declaratórios e manuais, identificados por espécie e órgão. |

## Fontes e alcance inicial

A pesquisa começa no [Sistema Normas da Receita](https://normas.receita.fazenda.gov.br/sijut2consulta/consulta.action), com conferência no DOU. Para leis e decretos federais, use o texto do Planalto. A Receita pode regulamentar ou aplicar um diploma editado por outro órgão. O catálogo preserva essa autoria. A carga inicial reúne referências selecionadas e aponta para o inteiro teor hospedado pelos órgãos. Em 02/12/2026 a coleta local reconciliou 116.305 identificadores únicos com os 116.305 resultados da consulta pública, incluindo outros emissores. O índice contém metadados, ementas e links. Para reproduzir, execute `python atualizar_indice.py`. A rotina confere duplicatas e totais, grava JSONL por período em `indice/` e resume a execução em `cobertura.json`. O atributo `vigente` reproduz o indicador da fonte. Para a data do fato, confira o dispositivo e a produção de efeitos.

Os três projetos técnicos da Receita, com endereços e revisões fixadas, estão em [fontes-tecnicas.json](fontes-tecnicas.json).

## Atualização

O agente diário do Codex consulta as fontes primárias, acompanha alterações, retificações e revogações e amplia a carga histórica. Cada alteração deve conservar o link, as datas disponíveis e o histórico da redação. Onde houver apenas referência, abra o documento oficial antes de citar. Consulte o histórico Git para reproduzir a pesquisa.

O [índice da coleta de 2 de dezembro de 2026](edicoes/2026-12-02.zip) contém 116.305 registros únicos em JSONL, agrupados pelo período de publicação. Cada registro inclui `urlVisualizacao` para abrir o ato no sistema oficial.

## Inteiro teor e anexos

A pasta [textos](textos/) recebe gradualmente a resposta JSON oficial compactada e uma representação dos segmentos em Markdown. O [relatório por ato](coleta-textos.json) identifica a visão solicitada, a última consulta bem-sucedida, o hash SHA-256 da resposta e eventuais falhas. Anexos referenciados no JSON devem ser conferidos no portal. Para o imposto de renda, comece pela [IN RFB 1.500/2014](textos/2014/57670.md) e pela [IN RFB 1.700/2017](textos/2017/81268.md). A rotina dá prioridade a renda e reforma do consumo, percorre os demais identificadores e revisita textos antigos após o primeiro ciclo.

## Conferência diária e pesquisa por data

Use o [corte do índice](cobertura.json) para verificar a data da consulta e o total do SIJUT. Compare com o [corte dos textos](cobertura-textos.json) e a [auditoria temporal](auditoria/temporal/cobertura.json). Os processos publicam em momentos diferentes. A reconciliação do índice mede identificadores únicos. A conferência documental verifica o conteúdo dos arquivos.

- Os arquivos anuais em [auditoria/temporal](auditoria/temporal/) registram o marcador do índice, a ficha arquivada, o histórico disponível e as reconsultas por ID. A data de início da ficha pode referir-se a evento posterior à publicação.
- Em [excecoes.jsonl](auditoria/temporal/excecoes.jsonl), `original_exclusivo_confirmado` exige a orientação expressa do SIJUT para consultar o original e a marca de visão exclusiva na ficha conferida por SHA-256. Uma resposta 406 com outra mensagem continua pendente. A visão exclusiva identifica a edição disponível. Para avaliar a regra em uma data, confira alterações, revogações, transição e efeitos de cada dispositivo.
- As [divergências cadastrais](auditoria/temporal/pendencias-cadastrais.json) preservam os valores conflitantes. O [confronto de 17/12/2026](auditoria/temporal/revogacoes-2026-12-17.json) registra fontes, hashes, dispositivos e seis referências incertas. Verifique a continuidade da força normativa nos casos de revogação formal.
- O [lote do DOU](auditoria/dou/conferencia-25.json) distingue publicações resumidas, edições históricas aguardadas e inteiros teores conferidos. Uma página com ementa conta para a cobertura de PDF e mantém aberta a busca da decisão integral.

Para reproduzir a conferência de um índice reconciliado no dia, execute `python conferir_acervo.py` e `python conferir_temporal.py` na raiz do repositório. O primeiro valida os arquivos locais. O segundo consulta o SIJUT e grava as evidências no diretório temporal.

### Conferência de 21/12/2026

O [confronto com o DOU](auditoria/2026-12-17/revogacoes-dou.json) identifica 20 comandos em 26 divergências cadastrais. A [revisão complementar](auditoria/2026-12-21/revisao-temporal.json) preserva seis vínculos sem termo final comprovado e documenta as três reconsultas de versão após falhas de conexão. As datas por dispositivo têm alcance limitado ao texto indicado.

A validação temporal compara as remissões com os originais do SIJUT e grava o resultado em `auditoria/temporal/remissoes.json`. Uma versão local com hash diferente requer confronto próprio. Acompanhe as pendências de inteiro teor no [relatório de integridade](auditoria/temporal/integridade.json).

### Remissões e efeitos por dispositivo

O [confronto das 175 remissões](auditoria/2026-12-21/confronto-175.json) verifica a ligação ao original e compara o texto exibido nas duas visões do SIJUT. Em 168 casos o corpo visível coincidiu. Sete destinos exigem leitura do histórico, inclusive dois com redação tachada por republicação. O indicador de reavaliação do relatório de integridade compara arquivos de visões que podem ser diferentes.

A [análise por dispositivo](auditoria/2026-12-21/efeitos-dispositivos.json) cobre 21 eventos da amostra inicial e 13 eventos associados às sete diferenças. Inclui os anexos da Portaria SRRF07 75 e os seis vínculos históricos incertos. Conserve as datas cadastrais, a publicação, a vigência e os prazos de efeitos em campos distintos. Consulte também a [primeira publicação e a republicação da Portaria ALF/PGA 62](auditoria/2026-12-21/portaria-62.json).

A [reconciliação do lote](auditoria/2026-12-21/reconciliacao-remissoes.json) documenta a recuperação do destino 117960 após falha de conexão e as duas cópias suplementares. O relatório diário pode voltar a sinalizar diferenças de hash entre visões. Para este corte, compare os hashes por ID e visão antes de classificar uma diferença como alteração de redação.

### Acompanhamento da manutenção

O [resumo dos ciclos](https://github.com/henrippeters/RFB-BR/actions/workflows/monitorar-ciclos.yml) separa a data em curso dos três dias completos anteriores, no horário de Brasília. Considera somente agendamentos do índice, da cobertura temporal e da vigência dos 296 atos. Cada dia precisa ter pelo menos uma execução de cada rotina e todas devem concluir com sucesso. A execução do monitor apenas produz o relatório.

As [22 exceções de inteiro teor](auditoria/2026-12-21/excecoes-externas.json) estão separadas por dependência externa. A lista de referência permanece imutável e é comparada com a auditoria diária. A saída de um ID da lista requer conferência da cópia, dos anexos e da identidade. As [cláusulas de dezembro](auditoria/2026-12-21/efeitos-dezembro.json) distinguem vigência, efeitos, condições e prazos. O lote não cobre todo o acervo.

O [confronto de dezembro](auditoria/2026-12-21/efeitos-dezembro.json) registra também as datas do portal CGIBS e os hashes dos Atos Técnicos Conjuntos 15 a 17 e das Portarias Conjuntas 16 e 17. A aprovação de documentação técnica não estabelece por si só a obrigatoriedade de uso de um sistema por uma operação específica. Para créditos presumidos de 2027, consultar o evento de referência de cada dispositivo e os anexos correspondentes.

### Dispositivos com relevância temporal

O [inventário diário](auditoria/dispositivos/resumo.json) verifica a identidade e o hash das redações disponíveis e localiza expressões de vigência, efeitos, transição, revogação e prazo. Os arquivos anuais JSONL compactados em gzip guardam a posição no vetor original (a partir de 1), o identificador do segmento e o SHA-256 do campo textoIntegra em UTF-8. O mesmo ID pode ter mais de uma versão. O artigo indicado pode pertencer a uma citação. A ausência de expressão ou de corpo segmentado não determina a vigência.

A [revisão da IN 2352](auditoria/efeitos/2026/IN-2352.json) vincula o comando de revogação à redação inicial e às alterações intermediárias. A [Portaria 397](auditoria/efeitos/2026/SRRF06-397.json) distingue vigência, suspensão local e prazo sem data substitutiva expressa. As páginas estão no [manifesto do DOU](auditoria/2026-12-17/provas-dou.json).
