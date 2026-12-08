# ERP Contábil

[![CI](https://github.com/robertofogaca-fin/erp-contabil/actions/workflows/ci.yml/badge.svg)](https://github.com/robertofogaca-fin/erp-contabil/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Licença](https://img.shields.io/badge/licen%C3%A7a-MIT-green)

ERP didático, online e com login, feito em Python e Streamlit, para uma empresa de **serviços no Lucro Real**.
Contabilidade em partidas dobradas (plano inspirado no COSIF), notas fiscais recebidas com retenções e contas a pagar,
faturamento com tributos e contas a receber, destaque de CBS/IBS da Reforma Tributária e apuração dos tributos.
Tudo o que é fiscal ou financeiro gera o lançamento contábil automaticamente.

> Projeto de portfólio. Funciona de verdade para controle próprio e estudo, mas **não substitui um sistema
> contábil homologado** para a escrituração oficial de uma empresa (faltam, por exemplo, SPED/ECD e encerramento
> do exercício).

## O que ele faz

| Área | Funcionalidade |
|---|---|
| Acesso | Login com senha (bcrypt) que sobrevive ao F5 (sessão de 12 h, revogada no "Sair"), perfis **admin**, **contador** e **leitor**, troca de senha, ativação/desativação de usuários |
| Plano de contas | Hierarquia pelo código (`1.1.2.00.00` é filha de `1.1.0.00.00`), contas sintéticas e analíticas, natureza D/C, importação por CSV, plano padrão inspirado no COSIF |
| Lançamentos | Partidas dobradas com várias partidas por lançamento; débito = crédito, só contas analíticas, valores em `Decimal` com centavos |
| Importação de lançamentos | CSV em lote (100 mil partidas em segundos), com mapeamento de colunas, validação completa antes de gravar e opção de importar só os lançamentos válidos |
| Correções | Lançamentos **não são editados nem apagados**: corrige-se por estorno, que referencia o original e não pode ser repetido |
| Fechamento | Bloqueia lançamentos e estornos até a data fechada |
| Auditoria | Registro de logins (inclusive falhos), lançamentos, estornos, contas, usuários e fechamentos |
| NF recebidas | Fornecedor, número/série, emissão, vencimento, item da LC 116, conta de despesa; retenções de IRRF, PIS/COFINS/CSLL, ISS e INSS; gera o título a pagar pelo líquido e contabiliza. **Importação do XML da NFS-e Nacional**, com cadastro automático do fornecedor |
| Faturamento | Numeração sequencial por série, PIS 1,65% e COFINS 7,6% (não cumulativo), ISS, retenções feitas pelo cliente; gera o título a receber e contabiliza receita, tributos e retenções a compensar |
| Reforma Tributária | CBS 0,9% e IBS 0,1% destacados em cada nota (teste de 2026), só informativos |
| Contas a pagar/receber | Situação (a vencer, parcial, vencido, pago), saldo em aberto, **baixa parcial com juros, multa e desconto**, histórico e estorno de baixas |
| Tributos | Apuração do período: tributos sobre o faturamento, retidos a recolher, retidos a compensar e CBS/IBS destacados |
| Relatórios | Balancete (com totalização das sintéticas), razão com saldo acumulado, DRE e balanço com prova Ativo = Passivo + PL; exportação CSV pronta para o Excel |

## Arquitetura

```
app.py                  # entrada do Streamlit: login e navegação
erp/
  models.py             # tabelas (SQLAlchemy 2.x)
  db.py                 # conexão: Postgres online, SQLite local
  auth.py               # senhas, perfis e permissões
  contas.py             # plano de contas e hierarquia
  lancamentos.py        # partidas dobradas, estorno, fechamento
  parceiros.py          # fornecedores e clientes, validação de CNPJ/CPF
  fiscal.py             # cálculo de tributos e retenções, NF de entrada, faturamento, baixas
  importacao.py         # importação de lançamentos por CSV, validada e em massa
  nfse_xml.py           # leitura do XML da NFS-e de padrão nacional
  sessoes.py            # login persistente (token em cookie, só o hash no banco)
  relatorios.py         # balancete, razão, DRE, balanço
  auditoria.py
  dados/plano_contas_padrao.csv
  ui/                   # telas do Streamlit
tests/                  # pytest: regras contábeis, relatórios e telas
```

As regras contábeis ficam em `erp/` sem depender do Streamlit. A interface só chama essas funções,
então dá para trocar a tela (por uma API, por exemplo) sem reescrever a contabilidade.

## Rodar no seu computador

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements-dev.txt
pytest -q
streamlit run app.py
```

Sem `DATABASE_URL`, o app usa um SQLite local (`erp.db`). No primeiro acesso ele pede para criar o administrador.

## Publicar online (Supabase + Streamlit Community Cloud)

O Streamlit Cloud apaga arquivos locais quando o app reinicia, por isso os dados ficam num Postgres externo.

1. **Banco:** crie um projeto gratuito no [Supabase](https://supabase.com). Em *Project Settings → Database →
   Connection string*, copie a URL do **Session pooler** (porta 5432) e troque `[YOUR-PASSWORD]` pela senha do banco.
2. **App:** no [Streamlit Community Cloud](https://share.streamlit.io), crie um app apontando para este repositório
   e para `app.py`.
3. **Secrets:** em *Settings → Secrets*, cole (veja `.streamlit/secrets.toml.example`):
   ```toml
   DATABASE_URL = "postgresql://postgres.xxxx:SENHA@aws-0-sa-east-1.pooler.supabase.com:5432/postgres"
   SETUP_TOKEN = "um-texto-longo-e-aleatorio"
   ```
4. Abra o app, informe o `SETUP_TOKEN` e crie o administrador. As tabelas são criadas automaticamente.

O `SETUP_TOKEN` existe porque o link do app é público: sem ele, quem chegasse primeiro criaria o admin.

## Módulo fiscal: regras e contabilização

> **Didático.** A numeração da fatura é controle interno: não há emissão de NFS-e com validade jurídica nem envio
> a prefeitura, Receita Federal ou Comitê Gestor. As alíquotas são padrões editáveis em cada nota; a regra de cada
> caso concreto deve ser conferida na legislação.

| Tributo | Padrão | Observação |
|---|---|---|
| PIS / COFINS (faturamento) | 1,65% / 7,6% | Lucro Real, regime não cumulativo |
| ISS | 5% | Alíquota do município (2% a 5%) |
| IRRF retido | 1,5% | Serviços profissionais; até R$ 10,00 não é retido |
| PIS/COFINS/CSLL retidos | 0,65% + 3% + 1% | Total 4,65%; até R$ 10,00 não é retido |
| INSS retido | 11% | Cessão de mão de obra/empreitada |
| CBS / IBS | 0,9% / 0,1% | Teste de 2026: compensável com PIS/COFINS e com recolhimento dispensado para quem cumpre as obrigações acessórias, por isso não gera lançamento |

**NF recebida** (ex.: R$ 10.000 com IRRF, PIS/COFINS/CSLL e ISS retidos)

```
D 8.x       Despesa com o serviço            10.000,00
  C 4.9.5   Fornecedores a pagar                         8.885,00
  C 4.9.6.10 IRRF retido a recolher                        150,00
  C 4.9.6.20 PIS/COFINS/CSLL retidos a recolher            465,00
  C 4.9.6.30 ISS retido a recolher                         500,00
```

**Fatura emitida** (ex.: R$ 20.000 com IRRF, PIS/COFINS/CSLL e ISS retidos pelo cliente)

```
D 1.8.1    Clientes                          17.770,00
D 1.8.6.10 IRRF a compensar                     300,00
D 1.8.6.20 PIS/COFINS/CSLL a compensar          930,00
  C 7.1.7  Receita de serviços                          20.000,00
D 8.1.5.10 PIS sobre faturamento                330,00
D 8.1.5.20 COFINS sobre faturamento           1.520,00
D 8.1.5.30 ISS sobre faturamento              1.000,00
  C 4.9.7.10 PIS a recolher                                330,00
  C 4.9.7.20 COFINS a recolher                           1.520,00
  C 4.9.7.30 ISS a recolher                                  0,00
```

O ISS de R$ 1.000 retido pelo cliente quita o ISS devido: por isso não há ISS a recolher e o débito em Clientes
é o líquido de R$ 17.770.

Pagamento e recebimento baixam o título contra a conta bancária. Cancelar uma nota estorna o lançamento e cancela o
título (só é possível antes da baixa).

**Quem já usa a v0.1:** em *Plano de contas*, clique em **Atualizar plano padrão** para criar as contas do módulo
fiscal. As tabelas novas são criadas sozinhas na primeira execução.

## Importação de lançamentos (CSV)

Cada linha é uma partida; as linhas com o mesmo **lote** formam um lançamento. Há um modelo para baixar na tela
**Lançamentos → Importar CSV**:

```
lote;data;historico;conta;debito;credito
1;02/01/2026;Integralização de capital;1.1.2.00.00;100000,00;
1;02/01/2026;Integralização de capital;6.1.1.00.00;;100000,00
```

- Também aceita uma coluna de **valor** com outra de **natureza** (D/C), separador `;` ou `,`, datas `DD/MM/AAAA`
  ou `AAAA-MM-DD` e números `1.234,56` ou `1234.56`. Os nomes das colunas são reconhecidos automaticamente e podem
  ser ajustados na tela.
- O código da conta pode vir com o dígito verificador do COSIF (`1.1.2.00.00-2`).
- Antes de gravar, o ERP aponta, por linha, lote desbalanceado, conta inexistente ou sintética, data inválida ou em
  período fechado e linha com débito e crédito. Você escolhe se importa só os lançamentos válidos.
- A gravação é em massa e numa única transação.

## Importação do XML da NFS-e Nacional

Em **NF recebidas → Importar XML**, o ERP lê da própria nota: prestador, número, emissão, serviço (item da LC 116 a
partir do `cTribNac`), valor, IRRF, PIS/COFINS/CSLL, INSS, ISS retido e CBS/IBS. Se o prestador não estiver
cadastrado, entra como fornecedor. Você escolhe a conta de despesa e o vencimento e grava. A mesma nota não entra
duas vezes.

- A NFS-e informa PIS, COFINS e CSLL retidos somados (`vRetCSLL`); o ERP separa na proporção 0,65% / 3% / 1%.
- Se o líquido calculado não bater com o `vLiq` da nota (desconto, dedução), aparece um aviso para conferir.
- Há um XML fictício para teste em [`exemplos/nfse_exemplo.xml`](exemplos/nfse_exemplo.xml).
- O XML é lido com `defusedxml`, que bloqueia arquivos maliciosos.

## Baixas parciais, juros, multa e desconto

O valor quitado pode ser menor que o saldo (baixa parcial). Juros e multa saem ou entram além do principal; o
desconto quita principal sem passar pelo caixa.

```
Pagamento de R$ 1.000 com R$ 20 de multa e R$ 3,30 de juros
D 4.9.5    Fornecedores a pagar        1.000,00
D 8.1.4.10 Juros e multas pagos           23,30
  C 1.1.2  Depósitos bancários                    1.023,30

Recebimento de R$ 1.000 com R$ 50 de desconto
D 1.1.2    Depósitos bancários           950,00
D 8.1.4.20 Descontos concedidos           50,00
  C 1.8.1  Clientes                               1.000,00
```

Uma baixa pode ser estornada; o valor volta para o saldo do título. Para cancelar uma nota, as baixas dela precisam
estar estornadas.

**Quem já usa a v0.2:** clique em **Atualizar plano padrão** (Plano de contas) para criar as contas de juros, multas
e descontos. As tabelas novas são criadas sozinhas e os títulos já quitados continuam quitados.

## Plano de contas

O plano padrão segue a **estrutura de grupos do COSIF** (1 e 2 ativo, 4 passivo, 6 PL, 7 receitas, 8 despesas),
mas é **simplificado e sem dígito verificador**. Para usar o plano completo, importe um CSV com as colunas:

```
codigo;nome;natureza;analitica
1.1.0.00.00;DISPONIBILIDADES;D;N
1.1.1.00.00;Caixa;D;S
```

## Limitações conhecidas (próximas versões)

- Não há encerramento do resultado: no balanço, o saldo das contas de resultado aparece no PL como
  "Resultado do período (não encerrado)".
- Uma única empresa por banco de dados.
- Sem crédito de PIS/COFINS sobre serviços tomados e sem guias de recolhimento (DARF/DAM).
- Sem bloqueio de tentativas de login repetidas.

## Roadmap

- [x] Login que sobrevive ao F5 (v0.3)
- [x] Importação de lançamentos em lote (CSV) (v0.3)
- [ ] Encerramento do exercício (apuração do resultado)
- [x] Contas a pagar e a receber integradas à contabilidade (v0.2)
- [x] Importação do XML da NFS-e Nacional (v0.3)
- [x] Baixa parcial, juros, multa e desconto (v0.3)
- [ ] Créditos de PIS/COFINS não cumulativos e apuração mensal com guias
- [ ] Conciliação bancária (reaproveitando o [conciliador-sap](https://github.com/robertofogaca-fin/conciliador-sap))
- [ ] Multiempresa e centros de custo
- [ ] Bloqueio de login após tentativas falhas

## Licença

MIT. Dados de exemplo são fictícios.
