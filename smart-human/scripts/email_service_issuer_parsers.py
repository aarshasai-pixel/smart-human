"""Issuer and lender text extractors adapted from Arthvit/email-service.

Gmail, Firestore, password unlock, and Gemini calls stay in that repo. These functions
only read email text and already-extracted PDF text.
"""
import re
import unicodedata

def _ocr_clean(text):
    """Same collapse email-service loan parsers apply before their digit-rewritten regexes."""
    text = re.sub(r'\s+', ' ', text or '')
    text = text.replace('O', '0').replace('I', '1').replace('xa0', ' ')
    text = re.sub(r'(\w) (\w)', r'\1\2', text)
    text = re.sub(r'(\d),(\d)', r'\1\2', text)
    return text.strip()

# (marker, lender, (dest_field, pattern, needs_ocr_clean))
LENDER_FIELD_RULES = (
    ('FULLERTON|FICCL|MONEY VIEW', 'Fullerton', (
        ('loan_account_last4', 'mandate\\s*bounce\\s*charges\\D*\\d\\s*[a-zA-Z]+\\s*(MV\\d{12})', False),
        ('sanctioned_amount', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*([\\d]+\\.\\d{2})', False),
        ('rate_of_interest', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d]*\\.\\d{2}([\\d.]+)', False),
        ('processing_fees', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d]*\\.\\d+.{6}\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('net_disbursed_amount', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d.]+.{6}\\d+\\.\\d+\\.\\d+\\.\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('total_repayable', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d .%]+\\D*(\\d+\\.\\d{2})', False),
        ('apr', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d .%]+\\D*\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('tenure_months', 'mandate\\s*bounce\\s*charges\\D*\\d\\D*[\\d .%]+\\D*[\\d.]+\\D*(\\d+\\s*[a-zA-Z]{4,6})', False),
        ('current_emi', 'will\\s*be\\s*transferred\\s*to\\s*your\\s*account[\\d.]+.{6}\\D*\\d\\D*\\d{1,2}\\D*(\\d+\\.\\d{2})', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\s*by\\s*the\\s*borrower\\D*([\\d]+)', False),
    )),
    ('IIFL|INDIA INFOLINE', 'IIFL', (
        ('loan_account_last4', 'Loan\\s*No\\s*:\\s*([\\w\\d]{14})', False),
        ('sanctioned_amount', 'Total\\s*Loan\\s*Amount\\s*Sanctioned\\D*\\w*\\D*(\\d+)', False),
        ('rate_of_interest', 'Rate\\s*of\\s*1nterest\\*\\*\\s*([.\\d]+)', True),
        ('tenure_months', 'Loan\\s*Tenure\\s*\\:\\D*(\\d+.{6})', False),
        ('current_emi', 'Total\\s*EM1\\s*Amount\\s*\\*:\\s*([\\d.]+)', True),
        ('processing_fees', 'Processing\\s*Fees\\s*Paid\\D*(\\d+\\.\\d{2})', False),
        ('total_instalments', 'Total\\s*No\\.\\s*of\\s*1nstallments\\s*for\\s*repayment\\s*of\\s*Loan\\s*in\\s*EM1\\D*(\\d+)', True),
    )),
    ('AKARA', 'Akara', (
        ('sanctioned_amount', 'Loan\\s*sanctioned\\s*Amount\\D*(\\d+)', False),
        ('letter_date', 'disbursed\\s*on\\s*([\\d-]+)', False),
        ('tenure_months', 'Tenure\\D*(\\d+)', False),
        ('current_emi', 'EM1\\s*Amount\\D*([\\d.]+)', True),
        ('rate_of_interest', 'Rate\\s*of\\s*1nterest\\D*([\\d.]+.\\s*[a-z]+)', True),
        ('net_disbursed_amount', 'Net\\s*Disbursed\\s*Amount\\D*(\\d+)', False),
        ('processing_fees', 'Fee\\s*Charge\\D*([\\d,]+)', False),
    )),
    ('AXIS BANK|AXISBANK', 'Axis', (
        ('loan_account_last4', 'AgreementNumber\\s*\\:\\s*([A-Z]{3}\\d+)', False),
        ('sanctioned_amount', 'LoanAmount1NR\\.\\s*([\\d.]+)', True),
        ('letter_date', 'Dateofdisbursement\\s*\\:\\s*(\\w*\\D*\\d{4})', False),
        ('processing_fees', 'Processingfees\\D*1NR\\.\\s*(\\d+)', True),
        ('rate_of_interest', '1nterestrate\\s*\\:\\s*([.\\d]+)', True),
        ('tenure_months', 'Loantenure\\s*\\:\\s*(\\d+[a-z]+)', False),
        ('total_instalments', 'Totalinstallments\\s*\\:\\s*(\\d+)', False),
        ('current_emi', 'EM1payable\\s*\\:1NR\\.\\s*([\\d.]+)', True),
        ('net_disbursed_amount', 'DisbursedamountEM1payable\\D*1NR\\.\\s*(\\d+\\.\\d{2})', True),
    )),
    ('BAJAJ', 'Bajaj', (
        ('loan_account_last4', 'Loan\\s*No\\s*:\\s*([\\w\\d]{14})', False),
        ('sanctioned_amount', 'Loan\\s*Amount\\D*([\\d,]+)', False),
        ('current_emi', 'EM1\\D*([\\d,]+)', True),
        ('rate_of_interest', 'R01\\s*([\\d.]+)', True),
        ('tenure_months', 'Tenor\\D*(\\d+\\s*[a-z]{6})', False),
        ('processing_fees', 'Fee\\s*Charge\\D*([\\d,]+)', False),
    )),
    ('CHOLAMANDALAM|CHOLA', 'Cholamandalam', (
        ('loan_account_last4', 'Loan\\s*No\\s*:\\s*([\\w\\d]{14})', False),
        ('sanctioned_amount', 'LoanAmount(?:.*?):\\s*(\\d+)', False),
        ('processing_fees', 'Processing\\s*fees\\D*(\\d+)', False),
        ('net_disbursed_amount', 'Net\\s*disbursed\\s*amount\\D*(\\d+)', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\D*(\\d+)', False),
        ('apr', 'Annual\\s*Percentage\\s*Rate\\D*\\d\\D*([\\d.]+)', False),
        ('tenure_months', 'Tenor\\s*of\\D*(\\d+)', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*(\\d+)', False),
        ('current_emi', 'Amount\\s*of\\s*each\\s*instalment\\s*of\\s*repayment\\D*(\\d+)', False),
    )),
    ('DHANI', 'Dhani', (
        ('loan_account_last4', 'Loan\\s*account\\s*number\\s*(\\d+[A-Z]+\\d+)', False),
        ('sanctioned_amount', 'Amount\\s*Financed\\s*([\\d,]+\\.\\d{2})', False),
        ('current_emi', 'EM1\\s*Amount\\s*([\\d.]+)', True),
        ('rate_of_interest', 'Rate\\s*of\\s*1nterest\\s*(\\d+)', True),
    )),
    ('\\bDMI\\b', 'DMI FINANCE', (
        ('loan_account_last4', 'DMI\\s*(\\d+)', False),
        ('sanctioned_amount', 'Sanction Amount\\s*([\\d.]+)', False),
        ('tenure_months', 'Tenor \\(Months\\)\\s*(\\d+)', False),
    )),
    ('HERO FINCORP|HERO FINCORP', 'Hero FinCorp', (
        ('loan_account_last4', 'Loan\\s*No\\s*:\\s*([\\w\\d]{14})', False),
        ('sanctioned_amount', 'Sanctioned\\s*Loan\\s*Amount\\s*1NR\\s*([\\d,]+)\\d', True),
        ('rate_of_interest', '1nterest\\s*Rate\\s*([\\d.]+)', True),
        ('processing_fees', 'PF\\s*\\(inclusive\\s*of\\s*GST\\)\\s*1NR\\s*([\\d,]+)', True),
        ('apr', 'Annual\\s*Percentage\\s*Rate\\:\\D*([\\d.]+)', False),
        ('tenure_months', 'Term\\D*(\\d+months)', False),
        ('total_instalments', 'Total\\s*No\\.\\s*of\\s*EM1s\\D*(\\d+)', True),
        ('current_emi', 'Equated\\s*Monthly\\s*1nstallment\\s*\\(EM1\\)\\s*Amount\\s*1NR\\s*([\\d,]+)', True),
    )),
    ('IDFC', 'IDFC', (
        ('loan_account_last4', 'Unique Loan1DNo\\.([A-Z0-9]+)(?=Borrower)', True),
        ('sanctioned_amount', 'Loan\\s*Amount\\D*([\\d,]+)', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\s*by\\s*the\\s*borrower\\D*([\\d+]+\\.[\\d+]+)', False),
        ('rate_of_interest', 'your\\s*annual\\s*rate\\s*of\\s*interest\\D*([\\d+]+\\.[\\d+]+)', False),
        ('tenure_months', 'Loan\\s*Term\\s*\\D*(\\d+)', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*([\\d+]+)', False),
        ('processing_fees', 'Processing\\s*Fee\\s*\\D*([\\d.]+)', False),
        ('apr', 'APR\\s*-\\s*Effective\\s*annualized\\s*interest\\s*rate\\s*\\(in\\s*percentage\\)[^)]+\\)\\s*([\\d]+(?:\\.\\d+)?)%', False),
        ('current_emi', 'Amount\\s*of\\s*each\\s*instalment\\s*of\\s*repayment\\D*([\\d,]+)', False),
        ('repayment_frequency', 'Repayment\\s*frequency\\s*by\\s*the\\s*borrower\\s*([a-zA-Z]+)', False),
    )),
    ('INDUSIND', 'IndusInd', (
        ('loan_account_last4', 'LoanAccountNumber\\s*:\\s*Customer1d\\s*:\\s*([\\d]{12})', True),
        ('net_disbursed_amount', 'Loan\\s*Amount\\s*Disbursed\\D*([\\d.]+)', False),
        ('sanctioned_amount', 'Loan\\s*Amount\\s*Sanctioned\\D*([\\d.]+)', False),
        ('processing_fees', 'Processing\\s*Fee\\D*.\\D*([\\d.]+)', False),
        ('net_disbursed_amount', 'First\\s*Em1\\s*Date\\D*([\\d.]+)', True),
        ('rate_of_interest', 'First\\s*Em1\\s*Date\\D*\\d*\\.\\d*[A-Za-z]+\\s*([\\d.]+)', True),
        ('tenure_months', 'Term\\s*\\D*\\d+[^%]+\\%\\s*(\\d+\\s*\\([A-Za-z]+\\))', False),
        ('current_emi', 'EM1\\s*Amount\\D*[.*]+\\D*([\\d.]+)', True),
    )),
    ('INNOFIN', 'InnoFin', (
        ('loan_account_last4', 'bearing\\s*loan\\s*id\\s*([A-Z\\d\\-]+)', False),
        ('sanctioned_amount', 'Loan\\s*Amount\\s*Rs\\.\\s*([.\\d]+)', False),
        ('rate_of_interest', 'Monthly\\s*Rate\\s*([\\d.]+)', False),
        ('processing_fees', 'ProcessingFees\\s*\\(1ncludes\\D*([\\d.]+.{6,25})Annual', True),
        ('net_disbursed_amount', 'Net\\s*Disbursed\\s*Amount\\D*([\\d.]+)', False),
        ('apr', 'Annual\\s*Percentage\\s*Rate\\*\\D*(\\d+\\.\\d{2})', False),
        ('tenure_months', 'Tenure\\s*(\\d+)', False),
        ('total_instalments', 'Number\\s*of\\s*1nstallments\\D*(\\d+)', True),
        ('repayment_frequency', '1nstallment\\s*Frequency\\s*([a-zA-Z]+)', True),
        ('current_emi', '1nstallment\\s*Amount\\s*Rs\\.\\s*([\\d.]+)', True),
    )),
    ('KISETSU|KAISETSU|SAISON', 'Kisetsu Saison', (
        ('loan_account_last4', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED[a-zA-Z]+(MV\\d{12})', True),
        ('sanctioned_amount', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED[a-zA-Z]+MV\\d{12}([\\d]+\\.{1}\\d{2})', True),
        ('rate_of_interest', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED[a-zA-Z]+MV\\d{12}[\\d]+\\.{1}\\d{2}([\\d.]+)', True),
        ('processing_fees', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED\\D*[\\d]*\\.{1}\\d+.{6}\\d+\\.\\d{2}(\\d+\\.\\d{2})', True),
        ('net_disbursed_amount', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED\\D*[\\d.]+.{6}\\d+\\.\\d+\\.\\d+\\.\\d+\\.\\d{2}(\\d+\\.\\d{2})', True),
        ('total_repayable', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED\\D*[\\d .%]+\\D*(\\d+\\.\\d{2})', True),
        ('apr', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED\\D*[\\d .%]+\\D*\\d+\\.\\d{2}(\\d+\\.\\d{2})', True),
        ('tenure_months', 'K1SETSUSA1S0NF1NANCE\\s*\\(1ND1A\\)\\s*PR1VATEL1M1TED\\D*[\\d .%]+\\D*[\\d.]+.{5}(\\d+\\s*[a-zA-Z]{4,6})', True),
        ('current_emi', 'will\\s*be\\s*transferred\\s*to\\s*your\\s*account[\\d.]+.{6}\\D*\\d\\D*\\d\\D*(\\d+\\.\\d{2})', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\s*by\\s*the\\s*borrower\\D*([\\d]+)', False),
    )),
    ('KISSHT|SI CREVA', 'Si Creva', (
        ('loan_account_last4', 'Unique Loan1DNo\\.([A-Z0-9]+)(?=Borrower)', True),
        ('sanctioned_amount', 'Loan\\s*Amount\\D*(\\d+)', False),
        ('processing_fees', 'Processing\\s*charge\\D*1nclusive\\s*of\\s*GST\\s*\\)\\s*([\\d.]+)', True),
        ('net_disbursed_amount', 'Disbursement\\s*Amount\\s*\\(inRs\\.\\)\\D*([\\d.]+)', False),
        ('rate_of_interest', 'Annualized\\s*Rate\\s*of\\s*1nterest\\D*([\\d.]+)', True),
        ('apr', 'Annual\\s*Percentage\\s*Rate\\D*1?\\D*([\\d.]+)', False),
        ('letter_date', 'Disbursement\\s*Date\\s*([\\d-]+)', False),
        ('tenure_months', 'Tenure\\s*of\\s*the\\s*Loan\\D*(\\d+\\s*.[a-z]{2,8})', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*(\\d+)', False),
        ('current_emi', 'Amount\\s*of\\s*e?a?c?h?\\s*install?ments?\\D*(\\d+)', False),
    )),
    ('KRAZYBEE|KREDITBEE|KBNBFC', 'KRAZYBEE', (
        ('loan_account_last4', 'LOAN ID/ SERIAL ID\\s*(\\S+)', False),
        ('sanctioned_amount', 'Loan Amount INR\\s*(\\d+)', False),
        ('tenure_months', 'Tenure of Loan\\(In Months\\)\\s*(\\d+\\s*months)', False),
        ('rate_of_interest', 'Annualized Fixed Rate of Interest:\\s*([\\d.]+)%', False),
        ('apr', 'Annual Percentage Rate\\s*% Per Annum\\s*([\\d.]+)', False),
        ('processing_fees', 'Processing Fees INR\\s*(\\d+)', False),
        ('total_repayable', 'Total Amount to be paid by the BorrowerINR\\s*([\\d.]+)', False),
        ('current_emi', 'Amount of EMI Payable INR\\s*(\\d+)', False),
    )),
    ('MPOKKET', 'mPokket', (
        ('loan_account_last4', 'Unique LoanIDNo\\.([A-Z0-9]+)(?=Borrower)', False),
        ('sanctioned_amount', 'Principal\\s*Amount\\s*\\(INR\\)\\s*₹([\\d,]+)', False),
        ('total_repayable', 'Total\\s*Repay\\s*able\\s*Amount\\s*\\(INR\\)\\s*₹([\\d.,]+)', False),
        ('rate_of_interest', 'Annualized\\s*Rate\\s*of\\s*Interest\\s*\\(%\\s*Per\\s*Annum\\s*\\)\\s*([\\d.]+)', False),
        ('tenure_months', 'Loan\\s*Term\\s*(\\d+\\+?\\d+\\s*days)', False),
        ('total_instalments', 'Number\\s*of\\s*Repay\\s*ment\\s*Installment\\s*(\\d+)', False),
        ('processing_fees', 'Processing\\s*Fee\\s*\\+\\s*GST\\s*\\(INR\\)\\s*₹([\\d.]+)', False),
        ('apr', 'Annualized\\s*Percentage\\s*Rate\\s*\\(APR-\\s*%\\)\\s*([\\d.]+)', False),
    )),
    ('\\bNAVI\\b', 'Navi', (
        ('loan_account_last4', 'Loan\\s*No\\s*:\\s*([\\w\\d]{14})', False),
        ('sanctioned_amount', 'Loan\\s*Amount\\s*\\:\\D*\\d\\D*([\\d.]+)', False),
        ('rate_of_interest', 'Annualised\\s*R\\s*ate\\s*of\\s*1nterest\\D*([\\d.]+)', True),
        ('tenure_months', 'LoanT\\s*enure\\D*(\\d+[a-z]+)', False),
    )),
    ('NORTHERN ARC|NORTHERNARC', 'Northern Arc', (
        ('sanctioned_amount', 'Loan\\s*Amount\\D*(\\d+)', False),
        ('processing_fees', 'Processing\\s*fees\\D*(\\d+)', False),
        ('net_disbursed_amount', 'Net\\s*disbursed\\s*amount\\D*(\\d+)', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\D*(\\d+)', False),
        ('rate_of_interest', 'Annualised\\s*1nterest\\s*Rate([\\d.]+)', True),
        ('apr', 'Annual\\s*Percentage\\s*Rate\\D*\\d\\D*([\\d.]+)', False),
        ('repayment_frequency', 'Repayment\\s*frequency\\s*by\\s*the\\s*borrower\\s*([a-zA-Z]+)', False),
        ('tenure_months', 'Tenor\\s*of\\s*the\\s*Loan\\s*\\(in\\s*months\\)\\s*(\\d+\\s*[a-z\\(\\)]{4,8})', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*(\\d+)', False),
        ('current_emi', 'Amount\\s*of\\s*each\\s*instalment\\D*(\\d+)', False),
    )),
    ('ADITYA BIRLA|BIRLA', 'Aditya Birla', (
        ('loan_account_last4', 'Loan Account No:\\s*(\\w+)', False),
        ('current_emi', 'Due Amount \\(Overdue\\)\\s*Rs\\s*([\\d.]+)', False),
    )),
    ('PAYU|LAZYPAY', 'PayU', (
        ('sanctioned_amount', 'Facility\\s*amount\\s*applied\\s*for\\D*\\d\\D*([\\d,.]+)', False),
        ('net_disbursed_amount', 'Facility\\s*Eligibility\\s*Limit\\D*\\d\\D*([\\d,.]+)', False),
        ('current_emi', 'Tranche\\s*Eligibility\\s*Limit\\D*\\d\\D*([\\d,.]+)', False),
        ('rate_of_interest', '1nterest\\s*Rate\\s*per\\s*annum\\D*\\d\\D*\\d\\D*([\\d.]+\\D*[.\\d]+.{11})', True),
        ('tenure_months', 'The\\s*overall\\s*tenure\\s*of\\s*the\\s*Facility\\s*is\\D*(\\d+.{16,21})', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*(\\d+)', False),
    )),
    ('PIRAMAL', 'Piramal', (
        ('loan_account_last4', 'Your\\s*(?:Loan\\s*)?Account\\s*No.:\\s*([\\w]{15})', False),
        ('sanctioned_amount', 'Loan\\s*Amount\\s*Sanctioned\\D*([\\d\\.]+)', False),
        ('rate_of_interest', 'Present\\s*Rate\\s*of\\s*1nterest\\D*([\\d\\.]+)', True),
        ('current_emi', 'EM1\\s*Amount\\s*\\*\\D*([\\d\\.]+)', True),
        ('processing_fees', 'Processing\\s*Fee\\s*\\(1ncluding18\\D*([\\d\\.]+)', True),
        ('letter_date', 'Disbursement\\s*Date(\\d+\\-\\w+\\-\\d+)', False),
        ('tenure_months', 'Loan\\s*Tenure\\s*(\\d+)', False),
        ('net_disbursed_amount', 'Disbursed\\s*Amount\\s*Rs\\.\\s*([\\d\\.]+)', False),
    )),
    ('SAYYAM|PAYRUPIK', 'Sayyam', (
        ('loan_account_last4', 'Unique Loan1DNo\\.([A-Z0-9]+)(?=Borrower)', True),
        ('sanctioned_amount', 'Loan\\s*Amount\\D*([\\d,]+)', False),
        ('net_disbursed_amount', 'Net\\s*disbursed\\s*amount\\D*(\\d+)', False),
        ('current_emi', 'EM1\\s*Charges\\D*(\\d+)', True),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\s*by\\s*the\\s*borrower\\D*([\\d]+)', False),
        ('rate_of_interest', 'Annualized\\s*interest\\s*rate\\D*([\\d.]+)', False),
        ('tenure_months', 'Tenor\\s*of\\s*the\\s*Loan\\s*\\(\\s*in\\s*months\\/days\\)\\s*(\\d+\\s*[a-z]{4,6})', False),
        ('total_instalments', 'Number\\s*of\\s*instalments\\s*of\\s*repayment\\D*([\\d+]+)', False),
        ('repayment_frequency', 'Repayment\\s*frequency\\s*by\\s*the\\s*borrower\\s*([a-zA-Z]+)', False),
    )),
    ('TVS CREDIT|TVSCS', 'TVS Credit', (
        ('loan_account_last4', 'Agreement\\s*No\\s*Father\\s*Name\\s*(\\w+)', False),
        ('sanctioned_amount', 'Amount\\s*financed\\D*\\d+\\s*(\\d+)', False),
        ('processing_fees', 'Applicable\\s*Charges:\\D*(\\d+)', False),
        ('tenure_months', 'Amount\\s*financed\\s*(\\d+)', False),
        ('current_emi', 'Remark\\D*[\\d-]+\\s*(\\d+)', False),
        ('sanctioned_amount', 'Total\\s*Loan\\s*Amount:\\D*(\\d+)', False),
        ('processing_fees', 'Processing\\s*Fees\\D*(\\d+)', False),
        ('tenure_months', 'Tenure\\s*\\:\\D*(\\d+)', False),
        ('current_emi', 'EM1:\\s*Rs\\s*\\.\\s*(\\d+)', True),
    )),
    ('VIVRITI', 'Vivriti', (
        ('loan_account_last4', 'mandate\\s*bounce\\s*charges\\s*[a-zA-Z]+(MV\\d{12})', False),
        ('sanctioned_amount', 'mandate\\s*bounce\\s*charges\\s*[a-zA-Z]+MV\\d{12}([\\d]+\\.{1}\\d{2})', False),
        ('rate_of_interest', 'mandate\\s*bounce\\s*charges\\s*[a-zA-Z]+MV\\d{12}[\\d]+\\.{1}\\d{2}([\\d.]+)', False),
        ('processing_fees', 'mandate\\s*bounce\\s*charges\\D*[\\d]*\\.{1}\\d+.{6}\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('net_disbursed_amount', 'mandate\\s*bounce\\s*charges\\D*[\\d.]+.{6}\\d+\\.\\d+\\.\\d+\\.\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('total_repayable', 'mandate\\s*bounce\\s*charges\\D*[\\d .%]+\\D*(\\d+\\.\\d{2})', False),
        ('apr', 'mandate\\s*bounce\\s*charges\\D*[\\d .%]+\\D*\\d+\\.\\d{2}(\\d+\\.\\d{2})', False),
        ('tenure_months', 'mandate\\s*bounce\\s*charges\\D*[\\d .%]+\\D*[\\d.]+.{5}(\\d+\\s*[a-zA-Z]{4,6})', False),
        ('current_emi', 'will\\s*be\\s*transferred\\s*to\\s*your\\s*account[\\d.]+.{6}\\D*\\d\\D*\\d\\D*(\\d+\\.\\d{2})', False),
        ('total_repayable', 'Total\\s*amount\\s*to\\s*be\\s*paid\\s*by\\s*the\\s*borrower\\D*([\\d]+)', False),
    )),
)


def _last4(value):
    digits = re.sub(r"\D", "", value or "")
    return digits[-4:] if len(digits) >= 4 else None


def _number(value):
    if value is None:
        return None
    token = re.search(r"\d[\d,]*(?:\.\d+)?", str(value))
    if not token:
        return None
    try:
        num = float(token.group(0).replace(",", ""))
    except ValueError:
        return None
    return int(num) if num.is_integer() else num


def apply_lender_fields(flat, fields, issuer=None):
    """Fill loan fields from every email-service lender parser whose name is in the document."""
    blob = ((issuer or "") + "\n" + (flat or ""))[:4000]
    ocr = None
    for marker, lender, rules in LENDER_FIELD_RULES:
        if not re.search(marker, blob, re.I):
            continue
        fields.setdefault("lender", lender)
        for dest, pattern, needs_ocr in rules:
            if fields.get(dest) not in (None, ""):
                continue
            source = flat or ""
            if needs_ocr:
                if ocr is None:
                    ocr = _ocr_clean(flat or "")
                source = ocr
            match = re.search(pattern, source, re.I | re.S)
            if not match:
                continue
            raw = match.group(1).strip()
            if dest == "loan_account_last4":
                fields[dest] = _last4(raw) or raw
            elif dest in ("letter_date", "repayment_frequency"):
                fields[dest] = re.sub(r"\s+", " ", raw)[:40]
            elif dest == "tenure_months":
                digits = re.search(r"\d+", raw)
                fields[dest] = _number(digits.group(0)) if digits else None
            else:
                fields[dest] = _number(raw)
    _schedule(flat, fields)
    return fields


_SCHEDULE_BLOCK = re.compile(r"Repay\s*ment\s*Dates(.*?)Charges", re.I | re.S)
_SCHEDULE_ROW = re.compile(
    r"(\d+)\s*₹?\s*([\d,]+(?:\.\d+)?)\s*(\d{1,2}(?:st|nd|rd|th)?\s*\w+,?\s*\d{4})",
    re.I,
)
_KB_BLOCK = re.compile(r"Repayment Schedule(.*?)The Lender shall be", re.I | re.S)
_KB_ROW = re.compile(
    r"(\d+)\s*([\d.]+)\s*([\d.]+)\s*([\d.]+)\s*(\d+\s+\w+\s+\d{4})\s*([\d.]+)"
)


def _schedule(flat, fields):
    if fields.get("schedule"):
        return
    block = _KB_BLOCK.search(flat or "")
    rows = _KB_ROW.findall(block.group(1)) if block else []
    dates = [row[4] for row in rows]
    if not rows:
        block = _SCHEDULE_BLOCK.search(flat or "")
        if not block:
            return
        rows = _SCHEDULE_ROW.findall(block.group(1))
        dates = [row[2] for row in rows]
    if not dates:
        return
    fields["schedule"] = {
        "principal": fields.get("sanctioned_amount"),
        "tenure_months": fields.get("tenure_months") or len(dates),
        "emi": fields.get("current_emi"),
        "first_due_date": dates[0],
        "last_due_date": dates[-1],
    }


def normalize_card_token(token):
    if not isinstance(token, str):
        return ""
    out = []
    for ch in token:
        try:
            out.append(str(unicodedata.decimal(ch)))
        except (TypeError, ValueError):
            out.append(ch)
    return re.sub(r"[\s\-]+", "", "".join(out).strip())


def extract_last4_from_token(token):
    norm = normalize_card_token(token or "")
    digits = re.sub(r"\D", "", norm)
    if len(digits) < 4:
        return None
    masked = re.fullmatch(r"\d+[Xx*#]+(\d+)", norm)
    if masked:
        suffix = masked.group(1)
        return suffix[-4:] if len(suffix) >= 4 else None
    if re.search(r"[Xx*#]", norm) and not re.search(r"\d$", norm):
        return None
    return digits[-4:]


_PUA_DIGIT = {chr(0xE071 + i): str(i) for i in range(10)}
_HDFC_CARD = (
    re.compile(r"(?:Credit\s*)?Card\s*No\.?\s*[:.]?\s*[\d\s]*[\dXx*]+[Xx*\s\-]+(\d{4,})", re.I),
    re.compile(r"Card\s*no\.?\s*[:.]?\s*XX(\d{4})", re.I),
    re.compile(r"CASA\s*#?\s*ENDING\s*(\d{4})", re.I),
    re.compile(r"(?:card\s*)?ending(?:\s+with|\s+in)?\s*(\d{4})", re.I),
)
_PDF_CARD = (
    re.compile(r"Card\s*No\s*[:.]?\s*[\d\s]*[\dXx]+[Xx\s]+(\d{4,})", re.I),
    re.compile(r"Card\s*Number\s*[\d\s]*[Xx]+(\d{4,})", re.I),
    re.compile(r"Primary\s*Card\s*Number\s*\d+\D*([\d*]+)", re.I),
    re.compile(r"card\s*ending\D*(\d{4,})", re.I),
    re.compile(r"ending\s+(?:with|in)\s+(\d{4})", re.I),
    re.compile(r"[Xx]{2,}\s*(\d{4})", re.I),
    re.compile(r"\*{2,}\s*(\d{4})", re.I),
)
_RBL_BODY = (
    re.compile(r"Card\s*(?:No\.?|number)\s*\d{4}\s+XXXX\s+XXXX\s+(\d{4})", re.I),
    re.compile(r"(?:Card\s*(?:No\.?|number)|credit\s*card)[^\d]{0,40}\bXX(\d{4})\b", re.I),
    re.compile(r"(?:Card\s*(?:No\.?|number)|credit\s*card)[^\d]{0,40}\(XX(\d{4})\)", re.I),
    re.compile(r"XXXX\s+XXXX\s+XXXX\s+(\d{4})"),
)
_RBL_FILE = re.compile(r"(\d{4})-xxxx-xx-\d*?(\d{4})_", re.I)
_INDUS_BODY = (
    re.compile(r"Credit\s*Card\s*(?:number|#)\s*<?\s*\d{4}\s+XXXX\s+XXXX\s+(\d{4})", re.I),
    re.compile(r"XXXX\s+XXXX\s+XXXX\s+(\d{4})"),
)
_INDUS_PDF = re.compile(r"Card\s*(?:No\.?|Number)\s*[:.]?\s*[\dXx\s*]+[Xx*\s]+(\d{4})", re.I)
_BFSL_BODY = (
    re.compile(r"(?:EMI\s+(?:Card|Network\s+Card)(?:\s+number)?|Privilege\s+Card)\s+ending\s+(?:with\s+|in\s+)?[Xx*]{0,12}\s*(\d{4})\b", re.I),
    re.compile(r"Card\s+No\.?\s*[Xx]{8,}(\d{4})\b", re.I),
)
_SBI_DECLINED_C = re.compile(
    r"transaction(?:\s+done)?\s+at\s+([A-Za-z0-9* &\-.]{2,60}?)\s+for\s+"
    r"(?:Rs\.?|INR|₹)?\s*([\d,]+\.?\d*)\s+on\s+"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}).{0,120}?"
    r"(?:ending(?:\s+with)?\s*|Credit\s+Card\s+)"
    r"(?:[Xx*]{1,12}\s*)?(\d{2,4})\b",
    re.I | re.S,
)


def _first_last4(text, patterns):
    for pattern in patterns:
        match = pattern.search(text or "")
        if not match:
            continue
        last4 = extract_last4_from_token(match.group(1))
        if last4:
            return last4
    return None


def normalize_statement_text(text):
    raw = text or ""
    raw = "".join(_PUA_DIGIT.get(ch, ch) for ch in raw)
    return raw.replace("\uee54", ":").replace("\uee55", ".").replace("\ue093", "-").replace("\ue094", "-")


def card_last4_from_text(text, sender="", filename=""):
    """Card last 4 from the issuer patterns in email-service (HDFC, RBL, IndusInd, Bajaj EMI, generic PDF)."""
    blob = normalize_statement_text(text)
    who = ((sender or "") + " " + (filename or "")).lower()
    if "rbl" in who:
        found = _first_last4(blob, _RBL_BODY) or (_RBL_FILE.search(filename or "") and _RBL_FILE.search(filename).group(2))
        if found:
            return found
    if "indusind" in who:
        found = _first_last4(blob, _INDUS_BODY) or _first_last4(blob, (_INDUS_PDF,))
        if found:
            return found
    if "bajaj" in who:
        found = _first_last4(blob, _BFSL_BODY)
        if found:
            return found
    if "hdfc" in who:
        found = _first_last4(blob, _HDFC_CARD)
        if found:
            return found
    return _first_last4(blob, _HDFC_CARD) or _first_last4(blob, _PDF_CARD) or _first_last4(blob, _RBL_BODY) or _first_last4(blob, _BFSL_BODY)


def sbi_declined_c(plain):
    match = _SBI_DECLINED_C.search(plain or "")
    if not match:
        return None
    digits = match.group(4)
    return dict(merchant=match.group(1).strip(), amount=match.group(2), date=match.group(3),
                card=digits if len(digits) >= 4 else None)


_PLAIN_QUOTES = (
    re.compile(r"(?<![a-zA-Z])On\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),.+? wrote:\s*", re.I | re.S),
    re.compile(r"\n-{3,}\s*Original Message\s*-{3,}\s*\n", re.I),
    re.compile(r"\nFrom: .+\nSent: .+\n(?:To|Cc): .+\n", re.I | re.S),
    re.compile(r"\n_{5,}\s*\n"),
)


def strip_quoted_reply(text):
    """Drop the quoted earlier mail, same cuts as lender_interaction/thread_utils.py."""
    raw = text or ""
    lower = raw.lower()
    wrote = lower.rfind(" wrote:")
    if wrote != -1:
        raw = raw[:wrote]
        on = list(re.finditer(r"(?<![a-zA-Z])On\s", raw, re.I))
        if on:
            raw = raw[: on[-1].start()]
    else:
        cut = len(raw)
        for pattern in _PLAIN_QUOTES:
            match = pattern.search(raw)
            if match:
                cut = min(cut, match.start())
        raw = raw[:cut]
    lines = [line for line in raw.splitlines() if not line.startswith(">")]
    return "\n".join(lines).strip()
