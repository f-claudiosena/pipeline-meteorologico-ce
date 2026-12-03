# Pipeline Meteorológico do Ceará 🌦️

![CI](https://github.com/f-claudiosena/pipeline-meteorologico-ce/actions/workflows/ci.yml/badge.svg)
![Pipeline diário](https://github.com/f-claudiosena/pipeline-meteorologico-ce/actions/workflows/pipeline-diario.yml/badge.svg)

📊 **Relatório ao vivo, atualizado todo dia:** https://f-claudiosena.github.io/pipeline-meteorologico-ce/

Pipeline de dados (ETL) que coleta leituras horárias de **estações meteorológicas automáticas do Ceará**, decodifica, aplica controle de qualidade, carrega em **PostgreSQL** e gera um **relatório automático** de disponibilidade das estações, chuva e temperatura. Roda sozinho, de forma agendada, em **Docker**.

Além dos dados públicos do INMET, o projeto inclui uma **estação 3G simulada**, que envia **mensagens binárias criptografadas (AES-256-GCM) para um servidor FTP**. O pipeline baixa os arquivos, descriptografa com a chave da estação e carrega as leituras no mesmo banco.

> Projeto inspirado na minha experiência na FUNCEME, onde trabalhei com dados de estações meteorológicas. Os dados do INMET são reais. A estação 3G, seu formato de mensagem e a criptografia são uma **simulação didática** e não reproduzem nenhum sistema real.

![Relatório gerado pelo pipeline](docs/relatorio_2025.png)

## Arquitetura

```
 INMET (dados reais) ──download──┐
                                 ├─► decodifica ─► valida e limpa ─► PostgreSQL ─► relatório HTML
 Estação 3G (simulada)           │   (CSV latin-1  (faixas físicas,   (upsert         (disponibilidade,
   empacota em binário,          │    ou AES-GCM)   consistência,      idempotente,    chuva, temperatura,
   criptografa e envia ─► FTP ───┘                  duplicatas)        log de          qualidade, execuções)
                                                                       execuções)
                         agendador: roda o ciclo completo a cada 24 h
```

| Módulo | Responsabilidade |
|---|---|
| `pipeline/inmet.py` | Baixa o arquivo anual do INMET (com cache) e decodifica os CSVs de cada estação |
| `pipeline/estacao3g.py` | Formato binário das mensagens, criptografia AES-256-GCM e coleta via FTP |
| `pipeline/validacao.py` | Controle de qualidade: faixas físicas, consistência entre variáveis, duplicatas, linhas vazias |
| `pipeline/banco.py` | Modelo do banco (SQLAlchemy) e carga idempotente (upsert) |
| `pipeline/executar.py` | Orquestra as etapas e registra cada execução (sucesso, erro, contadores) |
| `pipeline/relatorio.py` | Relatório HTML com gráficos, gerado a partir do banco |
| `pipeline/simulador.py` | Estação 3G simulada, com falhas de transmissão e de sensor injetadas |

## Resultados com os dados reais de 2025

Carga de **16 estações automáticas do INMET no Ceará** (140.160 registros horários):

- **109.595 registros vazios**: 8 das 16 estações ficaram **o ano inteiro sem transmitir** e outras 5 tiveram menos de 50% de disponibilidade. O relatório aponta quais precisam de manutenção.
- **79 valores rejeitados** pelo controle de qualidade, entre eles **radiação solar de até 7.037 kJ/m² em uma hora**. Esse valor é fisicamente impossível, porque o máximo que chega ao topo da atmosfera é cerca de 4.900 kJ/m²·h.
- **Estação 3G:** 365 arquivos diários e 8.760 mensagens criptografadas. **84 mensagens foram corrompidas na transmissão**, detectadas pela autenticação do AES-GCM e descartadas, sem gravar valores errados.

## Decisões técnicas

- **Carga idempotente.** A chave primária (estação, data/hora) com `INSERT ... ON CONFLICT DO UPDATE` permite reprocessar o mesmo arquivo sem duplicar. Isso é essencial porque o INMET atualiza o arquivo do ano corrente periodicamente.
- **Rejeitar, não "consertar".** Um valor impossível vira `NULL` e fica registrado na tabela `rejeicoes`, com o motivo. As outras medições da mesma hora são mantidas.
- **Cobertura mínima nas estatísticas.** Meses com menos de 70% das horas medidas ficam fora dos gráficos. Sem essa regra, uma estação que transmitiu só algumas horas do dia aparecia com média mensal de 34 °C.
- **Criptografia autenticada (AES-GCM).** Além de esconder o conteúdo, ela garante a integridade: um único bit alterado faz a mensagem ser rejeitada.
- **Segredos fora do código.** A chave da estação, as senhas e a URL do banco vêm de variáveis de ambiente (`.env`, que não vai para o Git).
- **Rastreabilidade.** Cada execução fica na tabela `execucoes`, com status, erro e contadores (lidas, gravadas, rejeitadas, vazias, duplicadas, mensagens inválidas).
- **Mesmo código em dois bancos.** Roda em SQLite para desenvolvimento e em PostgreSQL em produção. O CI testa nos dois.

## Execução automática (GitHub Actions)

O workflow [`pipeline-diario.yml`](.github/workflows/pipeline-diario.yml) roda **todo dia às 07:00 (horário de Fortaleza)** nos servidores do GitHub:

1. sobe um **PostgreSQL** e o **servidor FTP** da estação 3G;
2. baixa e carrega os dados do INMET do ano anterior e do ano corrente;
3. a estação 3G simulada envia as mensagens criptografadas, e o pipeline coleta, descriptografa e carrega;
4. gera os relatórios e publica no **GitHub Pages**.

A chave da estação e a senha do FTP ficam em **GitHub Secrets**, nunca no código.

## Como rodar

### Com Docker (PostgreSQL + FTP + pipeline agendado)

```bash
cp .env.example .env          # preencha as senhas e gere a chave:
python -c "import secrets; print(secrets.token_hex(32))"

docker compose up -d                          # banco, FTP e pipeline agendado
docker compose run --rm simulador             # estação 3G envia 60 dias de mensagens
docker compose run --rm pipeline agendar --uma-vez --ano 2025   # roda um ciclo agora
```

O relatório é salvo em `relatorios/relatorio_<ano>.html`.

### Localmente (SQLite, sem instalar banco)

```bash
pip install -r requirements.txt
python -m pipeline inmet --ano 2025           # baixa (~90 MB), valida e carrega
python -m pipeline relatorio --ano 2025

# estação 3G (em outro terminal: python -m pipeline ftp-servidor)
export CHAVE_ESTACAO_3G=$(python -c "import secrets; print(secrets.token_hex(32))")
python -m pipeline simular-3g --ano 2025
python -m pipeline estacao-3g
```

### Testes

```bash
pip install -r requirements-dev.txt
pytest
```

Os testes cobrem:
- decodificação dos formatos novo e antigo do INMET;
- cada regra de validação;
- criptografia (ida e volta, chave errada, byte corrompido);
- coleta via FTP real (servidor em memória);
- idempotência da carga, registro de falhas e geração do relatório.

O CI roda os testes em SQLite e em PostgreSQL, depois constrói a imagem Docker.

## Tecnologias

Python 3.12 · Pandas · SQLAlchemy 2 · PostgreSQL · cryptography (AES-GCM) · FTP (ftplib/pyftpdlib) · Matplotlib · Pytest · Docker Compose · GitHub Actions

## Fonte dos dados

[INMET – Dados Históricos Anuais](https://portal.inmet.gov.br/dadoshistoricos), estações automáticas.
