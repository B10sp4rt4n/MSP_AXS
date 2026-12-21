"""Bounded, local extraction of the CFE bimonthly PDF text layout."""
import io
import json
import re
import subprocess
import sys
import unicodedata
from datetime import date
from decimal import Decimal


PARSER_VERSION = 'cfe-bimestral-v1'
MAX_READING_BYTES = 2 * 1024 * 1024
MAX_PAGES = 4
MONTHS = {m: i for i, m in enumerate('ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC'.split(), 1)}
DAY = r'\d{1,2} [A-Z]{3} \d{2}'
INT = r'(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,10})'
MONEY = rf'-?{INT}\.\d{{2}}'


class ReadingUnavailable(ValueError):
    """The file cannot be reliably decomposed; leave its dossier unchanged."""


def normalize(raw):
    # Preserve line boundaries while removing spacing and accent variations.
    raw = unicodedata.normalize('NFKD', raw.upper())
    return '\n'.join(' '.join(''.join(c for c in line if not unicodedata.combining(c)).split())
                     for line in raw.splitlines())


def cfe_date(value):
    d, m, y = value.split()
    return date(2000 + int(y), MONTHS[m], int(d)).isoformat()


def decimal(value):
    return Decimal(value.replace(',', ''))


def amount(value):
    return format(decimal(value), '.2f')


def single(pattern, raw):
    matches = re.findall(pattern, raw, re.MULTILINE)
    if len(matches) != 1:
        raise ReadingUnavailable('Missing or ambiguous field')
    return matches[0]


def parse_text(first_page, other_pages=''):
    first = normalize(first_page)
    if not re.search(r'\b(?:COMISION FEDERAL DE ELECTRICIDAD|CFE370814QI0)\b', first):
        raise ReadingUnavailable('Unsupported issuer')
    start, end = single(rf'^PERIODO FACTURADO: *({DAY}) *[-–] *({DAY})$', first)
    start, end = cfe_date(start), cfe_date(end)
    due = cfe_date(single(rf'^LIMITE DE PAGO: *({DAY})$', first))
    cutoff = cfe_date(single(rf'^CORTE A PARTIR: *({DAY})$', first))
    if not start <= end <= due <= cutoff:
        raise ReadingUnavailable('Inconsistent dates')
    tariff = single(r'^TARIFA: *([0-9A-Z]{1,4})(?= *NO\.|$)', first)
    portada = single(rf'TOTAL A PAGAR: *(?:\n[^$\n]*){{0,3}}\$ *({INT}(?:\.\d{{2}})?) *$', first)

    tiers = []
    for label, key in [('BASICO', 'basic'), ('INTERMEDIO', 'intermediate'), ('EXCEDENTE', 'excess')]:
        row = re.findall(rf'^{label} ({INT}) ({INT}\.\d{{3,6}}) ({MONEY})$', first, re.MULTILINE)
        if len(row) > 1:
            raise ReadingUnavailable('Ambiguous consumption band')
        if row:
            kwh, unit, subtotal = row[0]
            tiers.append({'key': key, 'kwh': int(decimal(kwh)), 'unit_price': format(decimal(unit), 'f'),
                          'subtotal': amount(subtotal)})

    meter = single(rf'^(?:ENERGIA \(KWH\) )?({INT}) ({INT}) ({INT})$', first)
    current, previous, total_kwh = map(lambda s: int(decimal(s)), meter)
    if current - previous != total_kwh or not tiers or sum(t['kwh'] for t in tiers) != total_kwh:
        raise ReadingUnavailable('Consumption cannot be reconciled')

    # Only values from the right-hand payment table; never the wholesale
    # table, any remittance barcode or the account holder's identifiers.
    breakdown = first.partition('DESGLOSE DEL IMPORTE A PAGAR')[2].partition('APOYO GUBERNAMENTAL')[0]
    names = {
        'energy': 'ENERGIA', 'vat': r'IVA 16%', 'period_charge': r'FAC\. DEL PERIODO',
        'public_lighting': r'DAP(?:\(\(?2\)\)?)?', 'previous_balance': 'ADEUDO ANTERIOR',
        'previous_payment': 'SU PAGO', 'total': 'TOTAL',
    }
    charges = {}
    for key, label in names.items():
        # ENERGY also labels a row of the unrelated left-hand table,
        # which is followed by several numeric columns, not end of line.
        charges[key] = amount(single(rf'(?<!\w){label} ({MONEY})$', breakdown))
    if decimal(charges['energy']) + decimal(charges['vat']) != decimal(charges['period_charge']):
        raise ReadingUnavailable('Period subtotal cannot be reconciled')
    balance = decimal(charges['previous_balance']) + decimal(charges['previous_payment'])
    if decimal(charges['period_charge']) + decimal(charges['public_lighting']) + balance != decimal(charges['total']):
        raise ReadingUnavailable('Payment breakdown cannot be reconciled')

    history = []
    for line in normalize(other_pages).splitlines():
        m = re.fullmatch(rf'DEL ({DAY}) AL ({DAY}) ({INT}) \$({MONEY}) +\$({MONEY})(?: +\$({MONEY}))?$', line)
        if m:
            p_from, p_to, kwh, billed, paid, _pending = m.groups()
            p_from, p_to = cfe_date(p_from), cfe_date(p_to)
            if not p_from <= p_to <= start or len(history) >= 24:
                raise ReadingUnavailable('Unexpected consumption history')
            history.append({'period_start': p_from, 'period_end': p_to, 'kwh': int(decimal(kwh)),
                            'billed_amount': amount(billed), 'reported_payment': amount(paid)})
    history.sort(key=lambda entry: entry['period_end'], reverse=True)

    difference = decimal(charges['total']) - decimal(portada)
    return {'provider': 'CFE', 'currency': 'MXN', 'tariff': tariff, 'period_start': start, 'period_end': end,
            'due_on': due, 'cutoff_from': cutoff, 'consumption_kwh': total_kwh,
            'meter_current_kwh': current, 'meter_previous_kwh': previous, 'bands': tiers,
            'charges': charges, 'previous_net_balance': format(balance, '.2f'), 'displayed_total': amount(portada),
            'total_difference': format(difference, '.2f'), 'history': history}


def extract(data):
    if not data or len(data) > MAX_READING_BYTES:
        raise ReadingUnavailable('Reading input exceeds limit')
    try:
        result = subprocess.run([sys.executable, '-m', __name__], input=data, timeout=8, check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={'PYTHONIOENCODING': 'utf-8'})
        draft = json.loads(result.stdout)
        if not isinstance(draft, dict):
            raise ValueError('Invalid worker result')
        return draft
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ReadingUnavailable('Unsupported or unreadable CFE PDF') from error


def _worker():
    # This worker is separate from the HTTP process, with no inherited service
    # credentials and bounded CPU, address space, input and output.
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    cap = 384 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    from pypdf import PdfReader
    raw = sys.stdin.buffer.read(MAX_READING_BYTES + 1)
    if not raw.startswith(b'%PDF-') or len(raw) > MAX_READING_BYTES:
        raise ReadingUnavailable('Invalid PDF')
    doc = PdfReader(io.BytesIO(raw), strict=True)
    if doc.is_encrypted or not 1 <= len(doc.pages) <= MAX_PAGES:
        raise ReadingUnavailable('Unsupported PDF')
    pages = [page.extract_text(extraction_mode='layout') for page in doc.pages]
    if sum(map(len, pages)) > 100_000:
        raise ReadingUnavailable('Reading output exceeds limit')
    print(json.dumps(parse_text(pages[0], '\n'.join(pages[1:])), separators=(',', ':')))


if __name__ == '__main__':
    _worker()
