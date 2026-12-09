"""Integer-cent calculations; reported values are retained separately."""
import copy
from .inputs import ReportInput


def calculate_month(row):
    income = row['maintenance'] + row['regularizations'] + row['extraordinary']
    funds = row['yearEndFund'] + row['gardenFund']
    flow = income - row['expenses'] - funds
    return {'income': income, 'funds': funds, 'before_funds': income - row['expenses'],
            'monthly_flow': flow, 'closing': row['opening'] + flow,
            'funds_difference': row['reportedFunds'] - funds,
            'closing_difference': row['reportedClosing'] - (row['opening'] + flow),
            'income_difference': row['reportedIncome'] - (row['opening'] + income)}


def format_amount(cents):
    return ('−' if cents < 0 else '') + '$' + f'{abs(cents)/100:,.2f}'


def snapshot(body: ReportInput):
    months = [m.model_dump() for m in body.months]
    observations = []
    def add(case_id, title, category, period, finding, action, requires_support=True):
        observations.append(dict(case_id=case_id, title=title, category=category, period=period,
                                 finding=finding, action=action, requires_support=requires_support))
    if any(m['opening'] and m['reportedIncome'] == m['opening'] + calculate_month(m)['income'] for m in months):
        add('ingresos', 'Separar ingresos y saldo anterior', 'Presentación', 'Periodo completo',
            'La fila de total de ingresos incorpora el saldo anterior. Los cobros nuevos se presentan por separado en el comparativo.',
            'Acordar la presentación de ingresos del periodo, saldo anterior y recursos después de incorporar ese saldo.', False)
    if any(m['reportedClosing'] != calculate_month(m)['monthly_flow'] for m in months):
        add('resultado', 'Distinguir flujo mensual y cierre acumulado', 'Presentación', 'Periodo completo',
            'El resultado reportado arrastra el saldo anterior. El flujo del mes y el cierre acumulado se muestran por separado.',
            'Acordar las etiquetas del informe y documentar qué representa el saldo arrastrado.', False)
    for index, month in enumerate(months):
        calculated = calculate_month(month)
        if calculated['funds_difference']:
            add('fondos-' + month['id'], 'Aclarar el total de fondos de ' + month['label'].lower(), 'Diferencia de suma', month['label'],
                f"El total de fondos reportado es {format_amount(month['reportedFunds'])}; el desglose suma {format_amount(calculated['funds'])}. Diferencia: {format_amount(calculated['funds_difference'])}.",
                'Solicitar la hoja de origen o una aclaración documentada de administración. Conservar el valor original y el criterio confirmado.')
        if calculated['closing_difference']:
            add('cierre-' + month['id'], 'Revisar el cierre de ' + month['label'].lower(), 'Diferencia de cierre', month['label'],
                'El cierre reportado no coincide con el saldo anterior más el flujo calculado desde el desglose.',
                'Revisar movimientos, comprobantes y el criterio de apartados antes de confirmar el cierre.')
        if index and month['opening'] != months[index - 1]['reportedClosing']:
            add('apertura-' + month['id'], 'Aclarar el saldo de apertura de ' + month['label'].lower(), 'Arrastre de saldo', month['label'],
                'El saldo de apertura no coincide con el cierre reportado del mes anterior.',
                'Documentar el ajuste de apertura y su respaldo antes de validar el arrastre.')
    if any(m['reportedClosing'] < 0 for m in months):
        add('saldo', 'Conciliar saldo negativo y reservas', 'Caja y bancos', 'Periodo completo',
            'Hay cierres negativos. El PDF agregado no acredita por sí solo saldos bancarios, caja, préstamos o pagos pendientes.',
            'Comparar estados de cuenta, caja y reservas. Identificar si los fondos son apartados, transferencias o pagos para evitar duplicar salidas.')
    add('cuotas', 'Completar el detalle de cuotas por unidad', 'Información faltante', 'Periodo completo',
        'El reporte importado es un resumen mensual. No asigna cobros, adeudos ni periodos pagados a casas o departamentos.',
        'Conciliar el padrón, las tarifas con vigencia y el detalle de pagos individuales antes de construir los estados de cuenta por unidad.')
    reserved = {o['case_id'] for o in observations}
    for extra in body.extra_observations:
        if extra.case_id in reserved:
            raise ValueError('Una observación adicional reemplaza una observación calculada')
        observations.append(extra.model_dump())
        reserved.add(extra.case_id)
    return {'months': copy.deepcopy(months), 'observations': observations}


def totals(months):
    return {'income': sum(calculate_month(m)['income'] for m in months),
            'expenses': sum(m['expenses'] for m in months),
            'funds': sum(calculate_month(m)['funds'] for m in months),
            'closing': calculate_month(months[-1])['closing'] if months else 0}
