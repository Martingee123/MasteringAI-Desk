"""Offline, searchable PDF typography using pypdf and an installed TrueType font.

No browser, network, rasterized text, or additional dependency is needed. The
font is embedded with a Unicode map so citations and original prose survive.
"""
from pathlib import Path
import os
import re
import struct
import json

from pypdf import PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                          NameObject, NumberObject, TextStringObject)


def font_path(bold=False):
    candidates = [Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts/arial.ttf',
                  Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
                  Path('/System/Library/Fonts/Supplemental/Arial.ttf')]
    for path in candidates:
        if path.is_file():
            if bold:
                other = path.with_name({'arial.ttf':'arialbd.ttf', 'DejaVuSans.ttf':'DejaVuSans-Bold.ttf',
                                        'Arial.ttf':'Arial Bold.ttf'}[path.name])
                if other.is_file():
                    return other
            return path
    raise ValueError('PDF export requires an installed Arial or DejaVu Sans TrueType font.')


class Font:
    def __init__(self, path):
        self.data = Path(path).read_bytes()
        def unpack(fmt, offset):
            return struct.unpack_from('>'+fmt, self.data, offset)
        self.tables = {}
        for i in range(unpack('H', 4)[0]):
            tag, _, offset, length = unpack('4sIII', 12+16*i)
            self.tables[tag.decode()] = (offset, length)
        head = self.tables['head'][0]
        self.units = unpack('H', head+18)[0]
        self.box = unpack('hhhh', head+36)
        self.ascent, self.descent = unpack('hh', self.tables['hhea'][0]+4)
        count = unpack('H', self.tables['hhea'][0]+34)[0]
        self.widths = [unpack('H', self.tables['hmtx'][0]+4*i)[0] for i in range(count)]
        cmap = self.tables['cmap'][0]
        self.glyphs = {}
        for i in range(unpack('H', cmap+2)[0]):
            platform, encoding, offset = unpack('HHI', cmap+4+8*i)
            start = cmap+offset
            if platform not in (0, 3) or unpack('H', start)[0] != 4:
                continue
            n = unpack('H', start+6)[0]//2
            ends = start+14
            starts, deltas, offsets = ends+2*n+2, ends+4*n+2, ends+6*n+2
            for j in range(n):
                lo, hi = unpack('H', starts+2*j)[0], unpack('H', ends+2*j)[0]
                delta, distance = unpack('h', deltas+2*j)[0], unpack('H', offsets+2*j)[0]
                for code in range(lo, min(hi, 65534)+1):
                    glyph = unpack('H', offsets+2*j+distance+2*(code-lo))[0] if distance else code
                    self.glyphs[code] = ((glyph+delta)&65535) if glyph or not distance else 0
        # Arial on Windows lacks a nonbreaking hyphen glyph. Render its visible
        # hyphen equivalent while retaining U+2011 in the PDF Unicode text map.
        if not self.glyphs.get(0x2011):
            self.glyphs[0x2011] = self.glyphs.get(0x2010, self.glyphs.get(45))

    def width(self, text, size):
        return sum(self.widths[min(self.glyphs.get(ord(c), 0), len(self.widths)-1)]
                   for c in text)*size/self.units

    def wrap(self, text, size, width):
        # Split overlong evidence IDs and URLs without losing any characters.
        lines, line = [], ''
        for word in text.split(' '):
            candidate = line+' '+word if line else word
            if self.width(candidate, size) <= width:
                line = candidate
                continue
            if line:
                lines.append(line)
            line = ''
            for char in word:
                if self.width(line+char, size) > width and line:
                    lines.append(line)
                    line = ''
                line += char
        return lines+[line] if line else lines or ['']


def export_pdf(markdown, path, title, *, charts=None, cover=None):
    font = Font(font_path())
    bold_font = Font(font_path(bold=True))
    chars = sorted(set(markdown+title+json.dumps(charts or {}, ensure_ascii=False)+
                       ''.join(chr(i) for i in range(32,127))+' ·'))
    if any(ord(c) > 65535 for c in chars):
        raise ValueError('This PDF font exporter supports Unicode BMP text only; Markdown remains available.')
    used = [c for c in chars if c not in '\n\r\t']
    if any(not font.glyphs.get(ord(c)) for c in used):
        raise ValueError('The installed PDF font cannot render all report characters.')
    writer = PdfWriter()
    def obj(value):
        return writer._add_object(value)
    def stream(data):
        value = DecodedStreamObject(); value.set_data(data)
        return obj(value)
    def dic(**values):
        return DictionaryObject({NameObject('/'+k): v for k, v in values.items()})
    def num(n):
        return NumberObject(round(n))
    cmap = '/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n/CMapName /DeskUnicode def /CMapType 2 def\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n'
    for start in range(0, len(used), 90):
        group = used[start:start+90]
        cmap += f'{len(group)} beginbfchar\n'+''.join(f'<{ord(c):04X}> <{ord(c):04X}>\n' for c in group)+'endbfchar\n'
    cmap += 'endcmap CMapName currentdict /CMap defineresource pop end end'
    def embed(face, name):
        embedded = DecodedStreamObject(); embedded.set_data(face.data)
        embedded[NameObject('/Length1')] = num(len(face.data))
        descriptor = obj(dic(Type=NameObject('/FontDescriptor'), FontName=NameObject('/'+name),
            Flags=num(32), FontBBox=ArrayObject([num(v*1000/face.units) for v in face.box]),
            ItalicAngle=num(0), Ascent=num(face.ascent*1000/face.units),
            Descent=num(face.descent*1000/face.units), CapHeight=num(720), StemV=num(80), FontFile2=obj(embedded)))
        mapping = bytearray(131072); widths = ArrayObject()
        for char in used:
            code = ord(char); glyph = face.glyphs.get(code)
            if not glyph:
                raise ValueError('The installed PDF font cannot render all report characters.')
            struct.pack_into('>H', mapping, 2*code, glyph)
            widths.extend([num(code),ArrayObject([num(face.width(char,1000))])])
        cid = obj(dic(Type=NameObject('/Font'), Subtype=NameObject('/CIDFontType2'),
            BaseFont=NameObject('/'+name), FontDescriptor=descriptor,
            CIDSystemInfo=dic(Registry=TextStringObject('Adobe'),Ordering=TextStringObject('Identity'),Supplement=num(0)),
            CIDToGIDMap=stream(bytes(mapping)), W=widths))
        return obj(dic(Type=NameObject('/Font'),Subtype=NameObject('/Type0'),BaseFont=NameObject('/'+name),
            Encoding=NameObject('/Identity-H'),DescendantFonts=ArrayObject([cid]),ToUnicode=stream(cmap.encode())))
    pdf_font, pdf_bold = embed(font,'DeskSans'), embed(bold_font,'DeskSansBold')
    navy, slate, teal = '0.07 0.13 0.22', '0.29 0.36 0.42', '0.02 0.42 0.43'
    pages, ops, y = [], [], 0
    def draw(text, x, baseline, size=10.5, color=navy, bold=False):
        ops.append(f'BT /{"F2" if bold else "F1"} {size} Tf {color} rg 1 0 0 1 {x} {baseline} Tm <{text.encode("utf-16-be").hex()}> Tj ET')
    def rect(x, baseline, width, height, color):
        ops.append(f'{color} rg {x} {baseline} {width} {height} re f')
    def new_page():
        nonlocal ops, y
        if ops:
            pages.append(ops)
        ops, y = [], 717
        rect(54,744,504,24,navy)
        draw('TEAM 9  /  ONE DESK', 63, 752, 9, '1 1 1', True)
        draw('EQUITY RESEARCH  |  SAVED EVIDENCE', 318,752,8,'0.75 0.87 0.88')
    def room(height):
        if y-height < 55:
            new_page()
    def paragraph(text, size=10.5, gap=8, color=navy, bold=False):
        nonlocal y
        face = bold_font if bold else font
        lines = face.wrap(text.replace('**', '').replace('`', ''), size, 504)
        room(min(len(lines), 3)*size*1.38+gap)
        for line in lines:
            room(size*1.38)
            draw(line, 54, y, size, color, bold); y -= size*1.38
        y -= gap
    def cards(rows):
        nonlocal y
        room(155)
        for i, (label,value) in enumerate(rows):
            x, top = 54+(i%3)*172, y-(i//3)*72
            rect(x,top-60,160,64,'0.93 0.96 0.97')
            rect(x,top+2,160,2,teal if i != 5 else navy)
            draw(label.upper(),x+10,top-13,8,slate,True)
            size = min(20, 140/max(bold_font.width(value,1),1))
            draw(value,x+10,top-42,size,teal if i!=5 else navy,True)
        y -= 153
    def chart_group(items):
        nonlocal y
        room(150)
        width = (504-12*(len(items)-1))/len(items)
        for i,item in enumerate(items):
            x, top = 54+i*(width+12),y
            rect(x,top-130,width,136,'0.96 0.97 0.98')
            draw(item['title'],x+10,top-13,10,navy,True)
            draw(item['unit'],x+10,top-28,8,slate)
            series = item['series']
            if not series:
                for j,line in enumerate(font.wrap(item.get('unavailable') or 'N/A',9,width-20)):
                    draw(line,x+10,top-57-j*12,9,slate)
                continue
            values = [entry['value']/item['divisor'] for entry in series]
            maximum = max(abs(value) for value in values) or 1
            for j,(entry,value) in enumerate(zip(series,values)):
                base = top-48-j*38
                draw(entry['label'],x+10,base,8,slate)
                value_text = f'{value:,.3f}' if item['divisor']==1e9 else f'{value:,.2f}x'
                draw(value_text,x+width-10-bold_font.width(value_text,9),base,9,navy,True)
                rect(x+10,base-15,width-20,9,'0.86 0.90 0.92')
                # Signed values never silently become positive bars.
                if value>=0:
                    rect(x+10,base-15,(width-20)*value/maximum,9,slate if j==0 else teal)
                else:
                    draw('Negative; see saved value',x+10,base-15,7,slate)
            draw('Zero baseline / own scale',x+10,top-120,7.5,slate)
        y -= 151
    new_page()
    lines = markdown.splitlines(); i = 0
    while i < len(lines):
        line = lines[i]
        if line == '<!-- pagebreak -->':
            new_page()
        elif line.startswith('<!-- charts:'):
            key = line.removeprefix('<!-- charts:').removesuffix(' -->')
            if charts and key in charts:
                chart_group(charts[key])
        elif line == '<!-- section-gap -->':
            room(110)
            y -= 12
        elif line.startswith('<!--'):
            pass
        elif line.startswith('#'):
            level = len(line)-len(line.lstrip('#'))
            if level==3 and line.endswith('| Saved Advisor recommendation'):
                room(95)
                text=line.lstrip('# ').strip()
                rect(54,y-40,504,49,'0.93 0.96 0.97')
                rect(54,y-40,4,49,teal)
                draw(text,66,y-20,16,navy,True)
                y-=56
                i+=1
                continue
            room(70 if level < 3 else 45)
            size = {1:28, 2:19, 3:12}.get(level,11)
            if cover and len(pages)==0 and level==2:
                size=11
            paragraph(line.lstrip('# ').strip(),size,11,navy if level<3 else teal,True)
        elif line.startswith('| '):
            rows = []
            while i < len(lines) and lines[i].startswith('|'):
                if not re.match(r'^\|[\s:|\-]+$', lines[i]):
                    rows.append([c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', lines[i])[1:-1]])
                i += 1
            i -= 1
            if cover and len(pages)==0 and rows[0]==['At a glance','Saved value']:
                cards(rows[1:])
                i += 1
                continue
            columns = max(map(len, rows))
            column_widths = ([165,70,70,199] if columns==4 else [230,137,137] if columns==3
                             else [320,184] if columns==2 else [504/columns]*columns)
            def table_row(row, header=False):
                nonlocal y
                face = bold_font if header else font
                wrapped = [face.wrap(cell,9,column_widths[col]-16) for col,cell in enumerate(row)]
                height = max(map(len, wrapped))*12+12
                room(height+3)
                if header:
                    rect(54,y-height+5,504,height,navy)
                for col, cell_lines in enumerate(wrapped):
                    for j, cell in enumerate(cell_lines):
                        x = 62+sum(column_widths[:col])
                        if not header and col and re.match(r'^(?:USD |[0-9]|N/A)',cell) and columns<4:
                            x=54+sum(column_widths[:col+1])-8-font.width(cell,9)
                        draw(cell,x,y-9-j*12,9,'1 1 1' if header else navy,header)
                y -= height
                ops.append(f'0.8 0.85 0.85 RG 0.3 w 54 {y+5} m 558 {y+5} l S')
            for n, row in enumerate(rows):
                if y-55 < max(len(font.wrap(c,9,column_widths[col]-16)) for col,c in enumerate(row))*12+12:
                    new_page()
                    if n:
                        table_row(rows[0], True)
                table_row(row, n == 0)
            y -= 14
        elif line.strip():
            if line.startswith('COMPLETED | Saved verified analysis | Filing '):
                room(67)
                rect(54,y-32,504,44,teal)
                draw('COMPLETED',66,y-10,17,'1 1 1',True)
                detail=line.split(' | ',1)[1]
                draw(detail,203,y-7,9,'1 1 1')
                y-=55
            elif line.startswith('Insight:'):
                room(len(font.wrap(line,10.5,504))*15+28)
                paragraph(line,10.5,12,teal,True)
            else:
                paragraph(line)
        i += 1
    pages.append(ops)
    for n, content in enumerate(pages, 1):
        ops = content
        ops.append('0.77 0.82 0.85 RG 0.5 w 54 46 m 558 46 l S')
        draw('TEAM 9 / HISTORICAL ANALYSIS / NOT A CURRENT QUOTE',54,31,7.5,slate)
        draw(f'{n} / {len(pages)}', 520, 31, 9)
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject('/Resources')] = dic(Font=dic(F1=pdf_font,F2=pdf_bold))
        page[NameObject('/Contents')] = stream('\n'.join(content).encode('ascii'))
    writer.add_metadata({'/Title': title, '/Author': 'Team 9 One Desk', '/Subject': 'Presentation of frozen saved evidence'})
    with Path(path).open('wb') as handle:
        writer.write(handle)
    return len(pages)
