from collections import Counter
from pathlib import Path
import numpy as np
from openpyxl import load_workbook
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from build_map import map_pdf

pilot = Path(__file__).resolve().parent
work = pilot / 'figures'
work.mkdir(exist_ok=True)
from build_database import (load_rows, LOCAL, MULTI, GROUP, ENTITY, UNKNOWN, RECENT,
                            HISTORICAL, UNDATED, REPORT_PERIOD, SOURCE_TYPES, PROFILE)

rows = load_rows(pilot)
book_path = pilot / 'enterprises.xlsx'
book = load_workbook(book_path, data_only=True)
sheet = book['Предприятия']
assert len(rows) == 546 and len({int(row['id']) for row in rows}) == 546
for ref, row in enumerate(rows, 10):
    assert sheet[f'B{ref}'].value == int(row['id'])
    assert sheet[f'D{ref}'].value == row['industry']
    assert (sheet[f'E{ref}'].value or '') == row['municipality']
    assert (sheet[f'I{ref}'].value or None) == (float(row['headcount']) if row['headcount'] else None)
    if row['headcount']:
        assert sheet[f'O{ref}'].hyperlink.target == row['count_url']
filled = [row for row in rows if row['headcount']]
assert len(filled) == 100
by_id = {int(row['id']): row for row in rows}
multi = 'Волосовский и Кингисеппский'
districts = Counter(row['analysis_municipality'] for row in filled)
scopes = (LOCAL, MULTI, GROUP, ENTITY, UNKNOWN)
time_classes = (RECENT, HISTORICAL, UNDATED)
scope_time = Counter((row['geographic_scope'], row['time_class']) for row in filled)
source_types = Counter(row['source_type'] for row in filled)
local_rows = [row for row in filled if row['geographic_scope'] == LOCAL]
recent_measured = [row for row in filled if row['time_class'] == RECENT and row['date_basis'] == REPORT_PERIOD]
recent_local = [row for row in recent_measured if row['geographic_scope'] == LOCAL]
recent_by_date = sum(row['time_class'] == RECENT for row in filled)
inn_count = sum(bool(row['inn']) for row in rows)
completed = Counter(row['industry'] for row in filled)
all_rows = Counter(row['industry'] for row in rows)
order = lambda pairs: sorted(pairs, key=lambda pair: (-pair[1], pair[0]))
sector_order = order(completed.items())
district_order = order((name, n) for name, n in districts.items() if name != multi)
known_date = sum(bool(row['period']) for row in filled)
qualifiers = {'Более', 'Свыше', 'Около', 'Порядка', 'Почти', '200+', '400+'}
approximate = sum(row['qualifier'] in qualifiers for row in filled)
values = np.array([float(row['headcount']) for row in local_rows])
q1, median, q3 = np.quantile(values, [0.25, 0.5, 0.75])
sizes = [
    ('Менее 100', int((values < 100).sum())),
    ('От 100 до менее 500', int(((values >= 100) & (values < 500)).sum())),
    ('От 500 до менее 1 000', int(((values >= 500) & (values < 1000)).sum())),
    ('1 000 и более', int((values >= 1000).sum())),
]
assert sum(districts.values()) == sum(completed.values()) == 100
assert sum(n for _, n in sizes) == len(local_rows)
assert len(district_order) == 17 and districts[multi] == 1
assert all_rows.total() == 546 and completed.total() == 100
assert known_date == 68 and approximate == 30

print('Локальные записи:', len(local_rows), 'из', len(filled))
print('Медиана:', median, 'Среднее:', round(values.mean(), 1))
print('Квартили:', q1, q3)
print('Охват:', Counter(r['geographic_scope'] for r in filled))
print('Локальные с периодом 2024–2026:', len(recent_local))
mac_fonts = Path('/System/Library/Fonts/Supplemental')
fonts = [mac_fonts / 'Arial.ttf', mac_fonts / 'Arial Bold.ttf']
if not all(f.exists() for f in fonts):
    fonts = ['DejaVuSans.ttf', 'DejaVuSans-Bold.ttf']
for name, font in zip(('Axis', 'AxisBold'), fonts):
    pdfmetrics.registerFont(TTFont(name, str(font)))

ink = HexColor('#1C2633')
muted = HexColor('#48576A')
grid = HexColor('#E2E9F0')
blue = HexColor('#255B86')
light = HexColor('#B1C4D5')

def bars(stem, pairs, title, caption, left, step, ticks, neutral=()):
    width = 460
    height = 68 + len(pairs) * step
    chart = Drawing(width, height)
    chart.add(Rect(0, 0, width, height, fillColor=HexColor('#FFFFFF'), strokeColor=None))
    chart.add(String(4, height - 19, title, fontName='AxisBold', fontSize=13, fillColor=ink))
    scale = (width - left - 28) / ticks[-1]
    plot_top = height - 34
    plot_bottom = 29
    for tick in ticks:
        x = left + tick * scale
        chart.add(Line(x, plot_bottom, x, plot_top, strokeColor=grid, strokeWidth=.7))
        chart.add(String(x, 15, str(tick), fontName='Axis', fontSize=8.5, fillColor=muted, textAnchor='middle'))
    for i, (name, count) in enumerate(pairs):
        y = plot_top - (i + .5) * step
        chart.add(String(left - 8, y - 3.2, name, fontName='Axis', fontSize=9.6, fillColor=ink, textAnchor='end'))
        if count:
            chart.add(Rect(left, y-4.9, count*scale, 9.8, fillColor=light if name in neutral else blue, strokeColor=None))
        chart.add(String(left + count*scale + 5, y - 3.3, str(count), fontName='AxisBold', fontSize=9.6, fillColor=ink))
    chart.add(String(width - 3, 3, caption, fontName='Axis', fontSize=7.5, fillColor=muted, textAnchor='end'))
    pdf = work / f'{stem}.pdf'
    renderPDF.drawToFile(chart, str(pdf))
    return pdf

sectors_for_chart = [(name.replace('Химическая промышленность','Химическая пром.').replace('Пищевая промышленность','Пищевая пром.'), n)
                     for name,n in sector_order if n >= 5]
other = 100 - sum(n for _, n in sectors_for_chart)
sector_chart = bars('01-otrasli', sectors_for_chart + [('Остальные отрасли', other)],
                    'Отрасли с пятью записями и более', 'Число записей с численностью', 156, 16, [0, 10, 20, 30, 40, 50], ('Остальные отрасли',))
district_chart = bars('02-rayony', district_order + [('Две территории вместе', 1), ('Лодейнопольский', 0)],
                      'География 100 записей', 'Число записей с численностью', 138, 14, [0, 5, 10, 15, 20, 25],
                      ('Две территории вместе',))
size_chart = bars('03-chislennost', sizes, 'Численность локальных объектов и организаций',
                  'Число записей в каждом интервале', 125, 22, [0, 5, 10, 15, 20, 25, 30])

map_path = work / '04-karta'
map_pdf(Path(__file__).with_name('districts.geojson'), dict(district_order), map_path.with_suffix('.pdf'))
