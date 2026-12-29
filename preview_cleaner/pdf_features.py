"""Classify PDF features on the already opened, authenticated document."""
from enum import Enum

import pymupdf


class State(str, Enum):
    EMPTY = 'empty'
    ACTIVE = 'active'
    UNKNOWN = 'unknown'


_READ_ERRORS = (ValueError, RuntimeError, pymupdf.mupdf.FzErrorBase)


LABELS = {
    'signatures': 'signatures or signature fields',
    'forms': 'interactive forms',
    'layers': 'layers',
    'tags': 'tagged content',
    'portfolio': 'portfolios',
    'associated': 'associated files',
    'scripts': 'document scripts',
    'attachments': 'PDF attachments',
}


def _present(obj):
    # A dangling reference can resolve to null. It is not an absent declaration.
    return obj.pdf_is_indirect() or not obj.pdf_is_null()


def _keys(obj):
    if not obj.pdf_is_dict() or obj.pdf_is_stream():
        return None
    return {obj.pdf_dict_get_key(i).pdf_to_name() for i in range(obj.pdf_dict_len())}


def _array(obj):
    if not obj.pdf_is_array():
        return State.UNKNOWN
    return State.ACTIVE if obj.pdf_array_len() else State.EMPTY


def _form(obj):
    keys = _keys(obj)
    if keys is None:
        return State.UNKNOWN
    get = obj.pdf_dict_gets
    if 'XFA' in keys:
        return State.ACTIVE
    fields = _array(get('Fields'))
    if fields != State.EMPTY:
        return fields
    if keys - {'Fields', 'DA', 'DR', 'NeedAppearances', 'SigFlags', 'CO'}:
        return State.UNKNOWN
    if 'DA' in keys and not get('DA').pdf_is_string():
        return State.UNKNOWN
    if 'DR' in keys and _keys(get('DR')) is None:
        return State.UNKNOWN
    if 'NeedAppearances' in keys:
        flag = get('NeedAppearances')
        if not flag.pdf_is_bool() or flag.pdf_to_bool():
            return State.UNKNOWN
    if 'CO' in keys:
        return _array(get('CO'))
    return State.EMPTY


def _layers(obj):
    keys = _keys(obj)
    if keys is None:
        return State.UNKNOWN
    groups = _array(obj.pdf_dict_gets('OCGs'))
    if groups != State.EMPTY:
        return groups
    if keys - {'OCGs', 'D'}:
        return State.UNKNOWN
    defaults = obj.pdf_dict_gets('D')
    config = _keys(defaults)
    if config is None or config - {'Order', 'ON', 'OFF', 'Locked', 'RBGroups', 'AS'}:
        return State.UNKNOWN
    if any(_array(defaults.pdf_dict_gets(k)) != State.EMPTY for k in config):
        return State.UNKNOWN
    return State.EMPTY


def _tags(obj):
    keys = _keys(obj)
    if keys is None or obj.pdf_dict_gets('Type').pdf_to_name() != 'StructTreeRoot':
        return State.UNKNOWN
    kids = obj.pdf_dict_gets('K')
    if kids.pdf_is_dict() or _array(kids) == State.ACTIVE:
        return State.ACTIVE
    if keys - {'Type', 'K'}:
        return State.UNKNOWN
    return _array(kids)


def _name_tree(obj):
    """Only explicit empty lists prove absence. Reject cycles and ambiguous nodes."""
    stack = [obj]
    visited = set()
    remaining = 4096
    while stack:
        node = stack.pop()
        number = node.pdf_to_num()
        if number:
            if number in visited:
                return State.UNKNOWN
            visited.add(number)
        keys = _keys(node)
        if keys == {'Names'}:
            names = node.pdf_dict_gets('Names')
            if not names.pdf_is_array() or names.pdf_array_len() % 2:
                return State.UNKNOWN
            if names.pdf_array_len():
                return State.ACTIVE
        elif keys == {'Kids'}:
            kids = node.pdf_dict_gets('Kids')
            if not kids.pdf_is_array() or kids.pdf_array_len() > remaining:
                return State.UNKNOWN
            remaining -= kids.pdf_array_len()
            stack.extend(kids.pdf_array_get(i) for i in range(kids.pdf_array_len()))
        else:
            return State.UNKNOWN
    return State.EMPTY


def _dictionaries(root, seen):
    """Follow live references only, including direct children and inherited fields.

    Process one child at a time. Page parents and linked objects can form cycles.
    Stream bytes are never decoded.
    """
    stack = [iter((root,))]
    remaining = 2_000_000
    while stack:
        obj = next(stack[-1], None)
        if obj is None:
            stack.pop()
            continue
        remaining -= 1
        if remaining < 0 or len(stack) > 4096:
            raise ValueError('PDF object graph exceeds the inspection limit.')
        number = obj.pdf_to_num()
        if number:
            if number in seen:
                continue
            seen.add(number)
        if obj.pdf_is_dict():
            yield obj
            stack.append(map(obj.pdf_dict_get_val, range(obj.pdf_dict_len())))
        elif obj.pdf_is_array():
            stack.append(map(obj.pdf_array_get, range(obj.pdf_array_len())))


def _signature_evidence(obj):
    get = obj.pdf_dict_gets
    if get('Type').pdf_to_name() in ('Sig', 'DocTimeStamp'):
        return State.ACTIVE
    ranges = get('ByteRange')
    if _present(ranges):
        # A stray empty ByteRange alone is not evidence of a signature.
        if _array(ranges) != State.EMPTY or any(_present(get(k)) for k in ('Contents', 'Filter', 'SubFilter')):
            return State.UNKNOWN
    return State.EMPTY


def _scan_live_objects(pdf, root, states):
    seen = set()
    for obj in _dictionaries(root, seen):
        get = obj.pdf_dict_gets
        kind = get('Type').pdf_to_name()
        subtype = get('Subtype').pdf_to_name()
        if get('FT').pdf_to_name() == 'Sig':
            states['signatures'] = State.ACTIVE
        elif states['signatures'] != State.ACTIVE:
            evidence = _signature_evidence(obj)
            if evidence != State.EMPTY:
                states['signatures'] = evidence
        if subtype == 'Widget':
            states['forms'] = State.ACTIVE
        if kind in ('OCG', 'OCMD'):
            states['layers'] = State.ACTIVE
        if kind == 'StructElem':
            states['tags'] = State.ACTIVE
        elif states['tags'] == State.EMPTY and (_present(get('StructParent')) or _present(get('StructParents'))):
            states['tags'] = State.UNKNOWN
        if kind == 'EmbeddedFile' or subtype == 'FileAttachment':
            states['attachments'] = State.ACTIVE
        if get('S').pdf_to_name() == 'JavaScript':
            states['scripts'] = State.ACTIVE
        associated = get('AF')
        if _present(associated) and states['associated'] != State.ACTIVE:
            value = _array(associated)
            if value != State.EMPTY:
                states['associated'] = value
    # A previous revision can leave actual signature data outside the live
    # catalog. Only ignore disconnected fields without signature evidence.
    if states['signatures'] == State.EMPTY:
        for xref in range(1, pdf.pdf_count_objects()):
            # Deleted objects leave free slots in the cross-reference table.
            if xref in seen or not pdf.pdf_object_exists(xref):
                continue
            obj = pdf.pdf_load_object(xref)
            if obj.pdf_is_dict() and _signature_evidence(obj) != State.EMPTY:
                states['signatures'] = State.UNKNOWN
                break


def detect_features(doc):
    """Classify catalog declarations and independently check live document data."""
    states = dict.fromkeys(LABELS, State.EMPTY)
    try:
        pdf = pymupdf.mupdf.pdf_document_from_fz_document(doc.this)
        root = pdf.pdf_trailer().pdf_dict_gets('Root')
        if not root.pdf_is_dict():
            raise ValueError('Missing document catalog.')
        get = root.pdf_dict_gets
        form = get('AcroForm')
        if _present(form):
            states['forms'] = _form(form)
            flags = form.pdf_dict_gets('SigFlags')
            if _present(flags):
                if not flags.pdf_is_int() or flags.pdf_to_int64() < 0:
                    states['signatures'] = State.UNKNOWN
                elif flags.pdf_to_int64() > 0:
                    states['signatures'] = State.ACTIVE
        if doc.get_sigflags() > 0 or _present(root.pdf_dict_getp('Perms/DocMDP')):
            states['signatures'] = State.ACTIVE
        for key, feature, classify in [('OCProperties', 'layers', _layers),
                                       ('StructTreeRoot', 'tags', _tags)]:
            obj = get(key)
            if _present(obj):
                states[feature] = classify(obj)
        if states['tags'] == State.EMPTY and root.pdf_dict_getp('MarkInfo/Marked').pdf_to_bool():
            states['tags'] = State.UNKNOWN
        if _present(get('Collection')):
            states['portfolio'] = State.ACTIVE if _keys(get('Collection')) else State.UNKNOWN
        names = get('Names')
        if _present(names):
            for key, feature in [('JavaScript', 'scripts'), ('EmbeddedFiles', 'attachments')]:
                tree = names.pdf_dict_gets(key)
                if not names.pdf_is_dict():
                    states[feature] = State.UNKNOWN
                elif _present(tree):
                    states[feature] = _name_tree(tree)
        _scan_live_objects(pdf, root, states)
    except _READ_ERRORS:
        # An incomplete traversal cannot establish the absence of signature fields.
        return {key: State.UNKNOWN if value == State.EMPTY else value for key, value in states.items()}

    try:
        if states['attachments'] == State.EMPTY and doc.embfile_count():
            states['attachments'] = State.ACTIVE
        for page in doc:
            if page.first_widget:
                states['forms'] = State.ACTIVE
            if any(a.type[0] == pymupdf.PDF_ANNOT_FILE_ATTACHMENT for a in (page.annots() or [])):
                states['attachments'] = State.ACTIVE
    except _READ_ERRORS:
        for feature in ('forms', 'attachments'):
            if states[feature] == State.EMPTY:
                states[feature] = State.UNKNOWN
    return states
