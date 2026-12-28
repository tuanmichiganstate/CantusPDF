"""Reversible page geometry and print-layout options for music projects."""
import html
import math
import pymupdf
from .core import CleanerError, MAX_PAGES

CONTENTS_PER_PAGE = 14

DEFAULT_EXPORT = dict(cover=False, contents=False, odd_starts=False, numbers=False,
                      number_start=1, number_from=1, number_position='Bottom center',
                      number_margin=18, flatten=False, optimize=True, image_quality="Original")


def export_options(model):
    supplied = model.get('export_options', {})
    if not isinstance(supplied, dict):
        raise CleanerError('Invalid export options.')
    options = {**DEFAULT_EXPORT, **supplied}
    if set(options) != set(DEFAULT_EXPORT):
        raise CleanerError('Unknown export option.')
    for key in ('cover', 'contents', 'odd_starts', 'numbers', 'flatten', 'optimize'):
        if type(options[key]) is not bool:
            raise CleanerError('Invalid export option: ' + key)
    for key in ('number_start', 'number_from'):
        if type(options[key]) is not int or not 1 <= options[key] <= 9999:
            raise CleanerError('Page numbering values must be 1–9999.')
    if options['number_position'] not in ('Bottom center', 'Bottom right', 'Top center', 'Top right'):
        raise CleanerError('Invalid page number position.')
    if options['image_quality'] not in ('Original', '300 dpi · high quality', '150 dpi · smaller file'):
        raise CleanerError('Invalid image quality preset.')
    margin = options['number_margin']
    if type(margin) not in (int, float) or not 4 <= margin <= 100:
        raise CleanerError('Number inset must be 4–100 pt.')
    return options


def valid_crop(crop):
    if not isinstance(crop, list) or len(crop) != 4 or any(type(v) not in (int, float) for v in crop):
        return False
    left, top, right, bottom = crop
    # Decimal margins such as 90% and 5% can leave just under .05 in binary.
    minimum = .05 - 1e-12
    return (0 <= left < right <= 1 and 0 <= top < bottom <= 1
            and right - left >= minimum and bottom - top >= minimum)


def validate_edits(track):
    edits = track.get('page_edits', {})
    if not isinstance(edits, dict) or len(edits) > track['count']:
        raise CleanerError('Invalid page edits.')
    if not edits:
        return
    pages = {str(i) for i in range(track['count'])}
    for key, edit in edits.items():
        if key not in pages or not isinstance(edit, dict):
            raise CleanerError('Invalid edited page.')
        rotation = edit.get('rotation', 0)
        if set(edit) - {'crop', 'rotation'} or type(rotation) is not int or rotation not in (0, 90, 180, 270):
            raise CleanerError('Page rotation must be a multiple of 90 degrees.')
        crop = edit.get('crop', [0, 0, 1, 1])
        if not valid_crop(crop):
            raise CleanerError('Crop must keep at least 5% of each page dimension.')


def rotate_point(x, y, rotation):
    return {0: (x,y), 90: (1-y,x), 180: (1-x,1-y), 270: (y,1-x)}[rotation]


def map_rect(rect, edit, inverse=False):
    """Map normalized original displayed coordinates to/from edited view."""
    x,y,w,h = rect
    l,t,r,b = edit.get('crop', [0,0,1,1])
    angle = edit.get('rotation', 0)
    points=[]
    for px,py in ((x,y),(x+w,y),(x,y+h),(x+w,y+h)):
        if inverse:
            px,py=rotate_point(px,py,(-angle)%360)
            points.append((l+px*(r-l),t+py*(b-t)))
        else:
            points.append(rotate_point((px-l)/(r-l),(py-t)/(b-t),angle))
    xs,ys=zip(*points)
    return [min(xs),min(ys),max(xs)-min(xs),max(ys)-min(ys)]


def apply_geometry(doc, track, selected):
    for key, edit in track.get('page_edits', {}).items():
        if int(key) not in selected:
            continue
        page=doc[int(key)]
        l,t,r,b=edit.get('crop',[0,0,1,1])
        box=page.rect
        crop=pymupdf.Rect(l*box.width,t*box.height,r*box.width,b*box.height)*page.derotation_matrix
        offset=page.cropbox_position
        crop += (offset.x,offset.y,offset.x,offset.y)
        page.set_cropbox(crop)
        page.set_rotation((page.rotation+edit.get('rotation',0))%360)


def layout_plan(model):
    options=export_options(model)
    contents_pages=math.ceil(len(model['tracks'])/CONTENTS_PER_PAGE) if options['contents'] else 0
    prefix=int(options['cover'])+contents_pages
    cursor=prefix
    songs=[]
    for track in model['tracks']:
        blank=bool(options['odd_starts'] and cursor%2)
        cursor+=int(blank)
        songs.append(dict(start=cursor,blank=blank,count=len(track['pages'])))
        cursor+=len(track['pages'])
    if cursor>MAX_PAGES:
        raise CleanerError('Print layout exceeds 300 pages, including cover, contents and blanks.')
    if options['numbers'] and options['number_from'] > cursor:
        raise CleanerError(f'Page numbering must begin on an output page between 1 and {cursor}.')
    return dict(prefix=prefix,contents_pages=contents_pages,songs=songs,total=cursor)


def text_box(page, rect, text, size=14, align='left'):
    spare,_=page.insert_htmlbox(rect,'<div>'+html.escape(text).replace('\n','<br>')+'</div>',
        css=f'* {{font-family: sans-serif; font-size: {size}pt; color: #123a56;}} div {{text-align: {align};}}',scale_low=1)
    if spare<0:
        raise CleanerError('Layout text is too long. Shorten the collection or song title.')


def _contents_pages(plan):
    """Yield each physical contents page and its song indices, positions and destinations."""
    offset = plan['prefix'] - plan['contents_pages']
    for part in range(plan['contents_pages']):
        start = part * CONTENTS_PER_PAGE
        songs = plan['songs'][start:start + CONTENTS_PER_PAGE]
        yield offset + part, [(start + row, 100 + row * 48, song['start']) for row, song in enumerate(songs)]


def _page_label(index, options):
    physical = index + 1
    if not options['numbers']:
        return str(physical)
    if physical < options['number_from']:
        return f'PDF {physical}'
    return str(options['number_start'] + physical - options['number_from'])


def add_front_matter(doc, model, plan):
    options=export_options(model)
    if options['cover']:
        page=doc.new_page(width=595,height=842)
        text_box(page,pymupdf.Rect(48,100,547,400),model['title'],30,'center')
        text_box(page,pymupdf.Rect(48,450,547,600),f"{len(model['tracks'])} bài hát",16,'center')
    for _, rows in _contents_pages(plan):
        page=doc.new_page(width=595,height=842)
        text_box(page,pymupdf.Rect(42,35,553,85),'Mục lục',24)
        for index, y, destination in rows:
            track=model['tracks'][index]
            title=(track['section']+' · ' if track['section'] else '')+(track['title'] or track['source_name'])
            text_box(page,pymupdf.Rect(42,y,490,y+46),title,11)
            text_box(page,pymupdf.Rect(495,y,553,y+46),_page_label(destination, options),11,'right')


def _page_origin(page):
    """Upper left of the displayed crop in PDF coordinates."""
    crop = page.cropbox
    x = crop.x1 if page.rotation in (180, 270) else crop.x0
    y = crop.y1 if page.rotation in (90, 180) else crop.y0
    return pymupdf.Point(x, page.mediabox.y1 - y)


def origin_view(page):
    point = _page_origin(page)
    return f'/XYZ {point.x:.6f} {point.y:.6f} 0'


def add_contents_links(doc, plan):
    for index, rows in _contents_pages(plan):
        page = doc[index]
        for _, y, destination in rows:
            target = doc[destination]
            point = _page_origin(target) * target.transformation_matrix
            page.insert_link({'kind': pymupdf.LINK_GOTO, 'from': pymupdf.Rect(42, y, 553, y+46),
                              'page': destination, 'to': point})


def at_origin(destination):
    point = destination.get('to')
    return isinstance(point, pymupdf.Point) and abs(point.x) <= .01 and abs(point.y) <= .01


def _text_in_box(words, box):
    # Glyph bounds can extend above the drawing rectangle. Use word centers.
    return ' '.join(word[4] for word in words
                    if box.x0 <= (word[0] + word[2]) / 2 <= box.x1
                    and box.y0 <= (word[1] + word[3]) / 2 <= box.y1)


def verify_navigation(doc, plan, options):
    for index, rows in _contents_pages(plan):
        links = sorted(doc[index].get_links(), key=lambda link: link['from'].y0)
        if len(links) != len(rows) or any(
            link['kind'] != pymupdf.LINK_GOTO or link.get('page') != destination
            or not at_origin(link)
            or link['from'] != pymupdf.Rect(42, y, 553, y+46)
            for link, (_, y, destination) in zip(links, rows)
        ):
            raise CleanerError(f'Page {index + 1}: contents link verification failed.')
        words = doc[index].get_text('words')
        for _, y, destination in rows:
            label = _text_in_box(words, pymupdf.Rect(495, y, 553, y+46))
            if label != _page_label(destination, options):
                raise CleanerError(f'Page {index + 1}: contents label verification failed.')
    if options['numbers']:
        for index in range(options['number_from'] - 1, len(doc)):
            page = doc[index]
            box = _number_box(page, options) * page.derotation_matrix
            if _text_in_box(page.get_text('words'), box) != _page_label(index, options):
                raise CleanerError(f'Page {index + 1}: printed number verification failed.')


def prepare_comment_icons(doc):
    """Preserve upright NoRotate comment icons when baking a rotated page."""
    rotations = {90: '0 1 -1 0', 180: '-1 0 0 -1', 270: '0 -1 1 0'}
    for page in doc:
        angle = page.rotation
        if not angle:
            continue
        for annot in page.annots():
            if annot.type[0] != pymupdf.PDF_ANNOT_TEXT or not annot.flags & pymupdf.PDF_ANNOT_IS_NO_ROTATE:
                continue
            kind, appearance = doc.xref_get_key(annot.xref, 'AP/N')
            if kind != 'xref':
                continue
            icon = int(appearance.split()[0])
            matrix = doc.xref_get_key(icon, 'Matrix')
            if matrix not in (('null', 'null'), ('array', '[1 0 0 1 0 0]')):
                continue
            box_type, box = doc.xref_get_key(icon, 'BBox')
            rect_type, rect = doc.xref_get_key(annot.xref, 'Rect')
            if box_type != 'array' or rect_type != 'array':
                continue
            # NoRotate anchors the icon at the upper left in PDF coordinates.
            x, bottom, right, top = map(float, rect[1:-1].split())
            w, h = right - x, top - bottom
            bounds = {90: (x, top, x+h, top+w), 180: (x-w, top, x, top+h),
                      270: (x-h, top-w, x, top)}[angle]
            # Wrap the appearance instead of rotating a resource shared by other pages.
            wrapper = doc.get_new_xref()
            doc.update_object(wrapper, f'<< /Type/XObject /Subtype/Form /BBox {box} '
                              f'/Matrix [{rotations[angle]} 0 0] /Resources << /XObject << /Icon {appearance} >> >> >>')
            doc.update_stream(wrapper, b'/Icon Do')
            doc.xref_set_key(annot.xref, 'AP', f'<< /N {wrapper} 0 R >>')
            doc.xref_set_key(annot.xref, 'Rect', '[' + ' '.join(map(str, bounds)) + ']')
            doc.xref_set_key(annot.xref, 'F', str(annot.flags & ~pymupdf.PDF_ANNOT_IS_NO_ROTATE))


def _number_box(page, options):
    box = page.rect
    inset = options['number_margin']
    x = box.width - inset - 54 if options['number_position'].endswith('right') else (box.width - 54) / 2
    y = inset if options['number_position'].startswith('Top') else box.height - inset - 16
    visible = pymupdf.Rect(x, y, x + 54, y + 16)
    if not box.contains(visible):
        raise CleanerError('Page is too small for the selected number inset.')
    return visible


def add_page_numbers(doc, options):
    if not options['numbers']:
        return
    right = options['number_position'].endswith('right')
    for index in range(options['number_from']-1,len(doc)):
        page = doc[index]
        visible = _number_box(page, options)
        # Refuse to cover score content, including raster scans and annotations.
        pix=page.get_pixmap(clip=visible,alpha=False,colorspace=pymupdf.csRGB)
        if (any(value < 240 for value in pix.samples)
                or any(not (visible & link['from']).is_empty for link in page.get_links())):
            raise CleanerError(f'Page {index+1}: numbering overlaps content. Change position/inset or disable numbering.')
        number = _page_label(index, options)
        annot=page.add_freetext_annot(visible*page.derotation_matrix,number,fontsize=10,
            fontname='Helv',text_color=(.07,.23,.34),align=2 if right else 1,rotate=page.rotation)
        annot.set_info(title='Cantus PDF',subject='PreviewCleanerPageNumber')
        annot.set_flags(pymupdf.PDF_ANNOT_IS_PRINT)
