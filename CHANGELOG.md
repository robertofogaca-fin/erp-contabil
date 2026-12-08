# Changelog

## v0.3.0
- Login persistente: a sessão sobrevive ao F5 (cookie com token aleatório; só o hash fica no banco). Sair, trocar
  a senha ou desativar o usuário derruba as sessões.
- Importação de lançamentos por CSV: mapeamento de colunas, débito/crédito ou valor + natureza, validação completa
  com erros por linha, opção de importar só os válidos e gravação em massa numa única transação.
- Importação do XML da NFS-e de padrão nacional, com cadastro automático do fornecedor e aviso quando o líquido
  difere do vLiq da nota.
- Baixa parcial de títulos, com juros, multa e desconto contabilizados; histórico e estorno de baixas.
- Validação de CNPJ alfanumérico.
- Consulta de lançamentos limitada aos 1.000 mais recentes do período (os relatórios consideram todos).

## v0.2.0
- Cadastro de fornecedores e clientes com validação de CNPJ/CPF.
- NF de serviço recebida: retenções (IRRF, PIS/COFINS/CSLL, ISS, INSS), contas a pagar e contabilização automática.
- Faturamento: numeração sequencial por série, PIS/COFINS do Lucro Real, ISS, retenções do cliente, contas a receber.
- CBS e IBS (teste de 2026) destacados nas notas, de forma informativa.
- Baixa de títulos contabilizada, cancelamento de notas com estorno e apuração de tributos do período.
- Plano de contas padrão com as contas do módulo fiscal e botão "Atualizar plano padrão".

## v0.1.0
- Login com perfis, plano de contas, lançamentos em partidas dobradas, estorno, fechamento de período,
  trilha de auditoria, balancete, razão, DRE e balanço.
