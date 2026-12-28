"""Qt page organization, reversible crop, and reviewed export layout."""
from copy import deepcopy
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QSize, QRectF
from PySide6.QtGui import QIcon, QColor, QPen
from PySide6.QtWidgets import (QDialog, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QAbstractItemView, QCheckBox, QSpinBox, QDoubleSpinBox,
    QComboBox, QTabWidget, QDialogButtonBox)
from .qt_common import JobRunner, image_from_result, warn
from .qt_prepare import label, button, ScoreView
from .pdf_layout import export_options, layout_plan, valid_crop
from .music_library import validate_model
from .ui_helpers import count_label


class WorkerDialog(QDialog):
    def __init__(self, owner, title):
        super().__init__(owner)
        self.owner=owner; self.shell=owner.shell
        self.session = owner.session
        self.setWindowTitle(title)
        self.runner=JobRunner(self.shell,self)
        self.status=label('', 'muted'); self.status.setWordWrap(True)
        self.runner.progress.connect(self.status.setText)
        self.runner.failure.connect(lambda text:(self.status.setText(text),warn(self,text)))
        self.finished.connect(self.cleanup)
        if not isinstance(owner, WorkerDialog):
            self.shell.track_dialog(self)

    def launch(self, operation, callback, *, cleanup=None, **options):
        request = dict(operation=operation, session=self.session, **options)
        return self.runner.start(request, callback, cleanup=cleanup)

    def cleanup(self, *_):
        self.runner.shutdown()


class ProjectEditor(WorkerDialog):
    def __init__(self, owner, title):
        super().__init__(owner, title)
        self.initial = owner.model
        self.revision = owner.revision

    def project_current(self):
        if self.owner.revision != self.revision:
            self.status.setText('Project changed. Close this dialog and reopen it to review the latest edits.')
            return False
        return True


class PageOrganizer(ProjectEditor):
    GROUP_SIZE = 12

    def __init__(self, owner):
        super().__init__(owner,'Organize / crop pages')
        self.resize(1040,720); self.setMinimumSize(820,580)
        self.index = owner.track_index
        self.loading = False
        self.selection = set()
        self.thumbnails = {}
        layout = QVBoxLayout(self)
        self.editor = QWidget()
        root = QVBoxLayout(self.editor)
        root.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor, 1)
        root.addWidget(label('Crop hides page edges; it is reversible and is not redaction.', 'muted'))
        row=QHBoxLayout()
        for text,fn in [('Select all',self.select_all),('Keep',lambda:self.keep(True)),('Omit',lambda:self.keep(False)),
                        ('↑',lambda:self.move(-1)),('↓',lambda:self.move(1)),('Rotate ↻',self.rotate),('Reset selected',self.reset)]:
            row.addWidget(button(text,fn))
        root.addLayout(row)
        self.grid=QListWidget(); self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust); self.grid.setIconSize(QSize(120,160))
        self.grid.setGridSize(QSize(155,205)); self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.grid.itemChanged.connect(self.checked)
        self.grid.itemSelectionChanged.connect(self.selection_changed)
        root.addWidget(self.grid,1)
        nav=QHBoxLayout()
        nav.addWidget(button('← Thumbnails',lambda:self.change_batch(-1),'quiet'))
        self.count=label('', 'muted'); nav.addWidget(self.count); nav.addStretch()
        nav.addWidget(button('Thumbnails →',lambda:self.change_batch(1),'quiet')); root.addLayout(nav)
        margins=QHBoxLayout(); self.margins=[]
        for text in ['Left %','Top %','Right %','Bottom %']:
            margins.addWidget(label(text,'muted')); spin=QDoubleSpinBox();spin.setRange(0,95);spin.setDecimals(1)
            spin.setSingleStep(1);margins.addWidget(spin);self.margins.append(spin)
        margins.addWidget(button('Apply margins',self.crop));root.addLayout(margins)
        tools=QHBoxLayout()
        tools.addWidget(button('Draw crop…',self.draw_crop));tools.addWidget(button('Detect white margins',self.auto_crop))
        tools.addStretch();root.addLayout(tools)
        layout.addWidget(self.status)
        actions=QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Apply)
        actions.rejected.connect(self.reject)
        self.apply_button = actions.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.clicked.connect(self.apply)
        footer = QHBoxLayout()
        footer.addWidget(button('Revert draft', self.revert, 'quiet'))
        footer.addStretch()
        footer.addWidget(actions)
        layout.addLayout(footer)
        self.runner.changed.connect(self.update_controls)
        self.runner.failure.connect(self.resume_thumbnails)
        self.revert()

    def update_controls(self):
        ready = self.runner.job is None or self.runner.rendering
        self.editor.setEnabled(ready)
        self.apply_button.setEnabled(ready)

    def selected(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.grid.selectedItems()]

    def sync_order(self):
        start=self.batch*self.GROUP_SIZE
        self.order[start:start+self.grid.count()]=[self.grid.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.grid.count())]

    def update_item(self, item, page):
        edit = self.track.get('page_edits', {}).get(str(page), {})
        text = f'Page {page+1}' + (' · Omitted' if page not in self.kept else '')
        if edit:
            text += '\n' + ('Crop ' if 'crop' in edit else '') + str(edit.get('rotation', 0)) + '°'
        item.setText(text)
        item.setForeground(QColor('#263f38' if page in self.kept else '#85877d'))

    def update_count(self):
        groups = (len(self.order) - 1) // self.GROUP_SIZE + 1
        self.count.setText(f'{len(self.kept)} kept / {len(self.order)} · {len(self.selection)} selected'
                           f' · Thumbnails {self.batch+1}/{groups}')

    def refresh(self):
        self.runner.cancel(); self.loading=True; self.grid.clear()
        start = self.batch * self.GROUP_SIZE
        pages = self.order[start:start + self.GROUP_SIZE]
        for page in pages:
            item=QListWidgetItem();item.setData(Qt.ItemDataRole.UserRole,page)
            item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if page in self.kept else Qt.CheckState.Unchecked)
            self.update_item(item, page)
            self.grid.addItem(item);item.setSelected(page in self.selection)
        self.loading=False
        self.update_margins()
        self.update_count()
        self.load_thumbnails()

    def resume_thumbnails(self):
        if self.runner.operation in ('library_auto_crop', 'library_crop_page'):
            self.load_thumbnails()

    def load_thumbnails(self):
        # An uncropped thumbnail depends only on page identity and rotation.
        edits = self.track.get('page_edits', {})
        keys = {}
        for i in range(self.grid.count()):
            item = self.grid.item(i)
            page = item.data(Qt.ItemDataRole.UserRole)
            keys[page] = (page, edits.get(str(page), {}).get('rotation', 0))
            if keys[page] in self.thumbnails:
                item.setIcon(self.thumbnails[keys[page]])
        self.thumbnails = {key: self.thumbnails[key] for key in keys.values() if key in self.thumbnails}
        missing = [p for p, key in keys.items() if key not in self.thumbnails]
        if not missing:
            return

        def receive(result):
            for image in result['images']:
                self.thumbnails[keys[image['page']]] = QIcon(image_from_result(image))
            for i in range(self.grid.count()):
                item = self.grid.item(i)
                item.setIcon(self.thumbnails[keys[item.data(Qt.ItemDataRole.UserRole)]])

        self.launch('library_thumbnails', receive, model=self.model, track=self.index, pages=missing, uncropped=True)

    def checked(self,item):
        if self.loading:return
        page=item.data(Qt.ItemDataRole.UserRole)
        checked = item.checkState() == Qt.CheckState.Checked
        if checked == (page in self.kept):
            return
        if checked:self.kept.add(page)
        else:self.kept.discard(page)
        self.update_item(item, page)
        self.update_count()

    def selection_changed(self):
        if self.loading:
            return
        self.selection = set(self.selected())
        self.update_margins()
        self.update_count()

    def update_margins(self):
        pages = self.selected()
        edit = self.track.get('page_edits', {}).get(str(pages[0]), {}) if pages else {}
        l, t, r, b = edit.get('crop', [0, 0, 1, 1])
        for spin, value in zip(self.margins, [l*100, t*100, (1-r)*100, (1-b)*100]):
            spin.setValue(value)

    def select_all(self):
        # Selection spans every page for multi-page crop/rotation operations.
        self.grid.selectAll()
        self.selection = set(self.order)
        self.update_count()

    def targets(self):
        self.sync_order()
        return [page for page in self.order if page in self.selection]

    def change_batch(self,delta):
        batch = self.batch + delta
        if not 0 <= batch * self.GROUP_SIZE < len(self.order):
            return
        self.sync_order()
        self.batch = batch
        self.selection.clear()
        self.refresh()

    def keep(self,value):
        if value:
            self.kept.update(self.selection)
        else:
            self.kept.difference_update(self.selection)
        for item in self.grid.selectedItems():
            item.setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
            self.update_item(item, item.data(Qt.ItemDataRole.UserRole))
        self.update_count()

    def move(self,delta):
        pages = self.targets()
        if not pages:
            return
        before = self.order[:]
        indices = range(len(self.order))
        for i in reversed(indices) if delta > 0 else indices:
            j = i + delta
            if (self.order[i] in self.selection and 0 <= j < len(self.order)
                    and self.order[j] not in self.selection):
                self.order[i], self.order[j] = self.order[j], self.order[i]
        if self.order != before:
            leading = pages[-1] if delta > 0 else pages[0]
            self.batch = self.order.index(leading) // self.GROUP_SIZE
            self.refresh()

    def set_edit(self, page, **changes):
        edits = self.track.setdefault('page_edits', {})
        key = str(page)
        edit = edits.get(key, {}).copy()
        edit.update(changes)
        if edit.get('rotation') == 0:
            edit.pop('rotation')
        if edit.get('crop') == [0, 0, 1, 1]:
            edit.pop('crop')
        if edit:
            edits[key] = edit
        else:
            edits.pop(key, None)
        if not edits and 'page_edits' not in self.initial['tracks'][self.index]:
            self.track.pop('page_edits')

    def rotate(self):
        if not self.selection:
            return
        for page in self.targets():
            edit = self.track.get('page_edits', {}).get(str(page), {})
            self.set_edit(page, rotation=(edit.get('rotation', 0) + 90) % 360)
        self.refresh()

    def apply_crops(self, crops):
        for page, crop in crops.items():
            self.set_edit(int(page), crop=crop)
        # Thumbnails show the uncropped source. Only the captions need updating.
        for item in self.grid.selectedItems():
            self.update_item(item, item.data(Qt.ItemDataRole.UserRole))
        self.update_margins()

    def crop(self):
        l,t,r,b=[s.value()/100 for s in self.margins]
        crop = [l, t, round(1-r, 3), round(1-b, 3)]
        if not valid_crop(crop):
            warn(self, 'Keep at least 5% of each page dimension.')
            return
        self.apply_crops({page: crop for page in self.targets()})

    def reset(self):
        for page in self.targets():
            self.set_edit(page, rotation=0, crop=[0, 0, 1, 1])
        self.refresh()

    def revert(self):
        self.model = deepcopy(self.initial)
        self.track = self.model['tracks'][self.index]
        self.kept = set(self.track['pages'])
        self.order = self.track['pages'] + [i for i in range(self.track['count']) if i not in self.kept]
        self.batch = 0
        self.selection.clear()
        self.status.clear()
        self.refresh()

    def auto_crop(self):
        pages=self.targets()
        if not pages:return
        def receive(result):
            self.apply_crops(result['crops'])
            self.resume_thumbnails()
            self.status.setText('Suggested crops applied to this draft. Review before applying pages.')
        self.launch('library_auto_crop',receive,model=self.model,track=self.index,pages=pages)

    def draw_crop(self):
        pages=self.targets()
        if not pages:return
        def receive(result):
            dialog=CropDialog(self,image_from_result(result))
            self.finished.connect(dialog.reject)
            if dialog.exec()==QDialog.DialogCode.Accepted:
                self.apply_crops({page: dialog.crop for page in pages})
            dialog.deleteLater()
            if self.runner in self.shell.runners:
                self.resume_thumbnails()
        self.launch('library_crop_page',receive,model=self.model,track=self.index,page=pages[0])

    def apply(self):
        if self.runner.job and not self.runner.rendering:
            return
        if not self.project_current():
            return
        self.sync_order()
        if not self.kept:warn(self,'Keep at least one page.');return
        candidate = deepcopy(self.model)
        candidate['tracks'][self.index]['pages'] = [p for p in self.order if p in self.kept]
        try:validate_model(candidate)
        except Exception as exc:warn(self,exc);return
        self.owner.apply_model(candidate)
        self.accept()


class CropView(ScoreView):
    def __init__(self,pixmap):
        super().__init__();self.scene().addPixmap(pixmap)
        self.rect=QRectF(0,0,pixmap.width(),pixmap.height());self.start=None;self.box=None;self.crop=[0,0,1,1]
        self.setDragMode(ScoreView.DragMode.NoDrag)

    def clamp(self,event):
        p=self.mapToScene(event.position().toPoint())
        return max(0,min(self.rect.width(),p.x())),max(0,min(self.rect.height(),p.y()))

    def mousePressEvent(self,event):
        self.start=self.clamp(event)

    def mouseMoveEvent(self,event):
        if self.start:
            x,y=self.clamp(event);a,b=self.start
            rect=QRectF(min(a,x),min(b,y),abs(a-x),abs(b-y))
            if self.box:self.scene().removeItem(self.box)
            self.box=self.scene().addRect(rect,QPen(QColor('#2e6253'),2))
            self.crop=[rect.left()/self.rect.width(),rect.top()/self.rect.height(),rect.right()/self.rect.width(),rect.bottom()/self.rect.height()]

    def mouseReleaseEvent(self,event):
        self.mouseMoveEvent(event);self.start=None


class CropDialog(QDialog):
    def __init__(self,parent,pixmap):
        super().__init__(parent);self.resize(700,700);self.setWindowTitle('Draw crop')
        layout=QVBoxLayout(self);layout.addWidget(label('Drag a rectangle around the content to keep.','muted'))
        self.view=CropView(pixmap);layout.addWidget(self.view,1)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Apply)
        buttons.rejected.connect(self.reject);buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        layout.addWidget(buttons)

    def apply(self):
        if not valid_crop(self.view.crop):warn(self,'Keep at least 5% of each page dimension.');return
        self.crop=self.view.crop;self.accept()


class ExportLayout(ProjectEditor):
    def __init__(self,owner):
        super().__init__(owner,'Export layout');self.resize(650,580)
        self.approved_draft = None
        self.preview_dialog = None
        self.preview_storage = None
        root=QVBoxLayout(self)
        tabs=QTabWidget();root.addWidget(tabs,1);self.fields={}
        self.original_options = export_options(self.initial)
        for title,keys in [('Document',['cover','contents','odd_starts']),('Page numbers',['numbers','number_start','number_from','number_position','number_margin']),('Print options',['flatten','optimize','image_quality'])]:
            page=QWidget();form=QFormLayout(page)
            names={'cover':'Add title cover','contents':'Linked contents','odd_starts':'Start each song on an odd page','numbers':'Add page numbers','number_start':'First printed number','number_from':'Begin on output page','number_position':'Position','number_margin':'Margin (points)','flatten':'Flatten all annotations','optimize':'Optimize PDF size','image_quality':'Image quality'}
            for key in keys:
                value=self.original_options[key]
                if type(value) is bool:
                    field=QCheckBox();field.setChecked(value);field.toggled.connect(self.refresh_summary)
                elif key=='number_position' or key=='image_quality':
                    field=QComboBox();field.addItems(['Bottom center','Bottom right','Top center','Top right'] if key=='number_position' else ['Original','300 dpi · high quality','150 dpi · smaller file']);field.setCurrentText(value);field.currentTextChanged.connect(self.refresh_summary)
                else:
                    field=QDoubleSpinBox() if key=='number_margin' else QSpinBox();field.setRange(4,100) if key=='number_margin' else field.setRange(1,9999)
                    field.setValue(value);field.valueChanged.connect(self.refresh_summary)
                self.fields[key]=field;form.addRow(names[key],field)
            if title=='Print options':
                hint=label('Flattening makes all annotations permanent in the exported copy. Keep the editable project. Private notes remain excluded. Reduced images require preview approval.','muted');hint.setWordWrap(True);form.addRow(hint)
            tabs.addTab(page,title)
        self.displayed_margin = self.fields['number_margin'].value()
        self.summary=label('', 'muted');root.addWidget(self.summary);root.addWidget(self.status)
        actions=QHBoxLayout();actions.addWidget(button('Cancel',self.reject,'quiet'));actions.addStretch()
        actions.addWidget(button('Apply',lambda:self.apply()));actions.addWidget(button('Preview final PDF',self.preview,'primary'));root.addLayout(actions)
        self.refresh_summary()

    def values(self):
        options={}
        for key,field in self.fields.items():
            options[key]=field.isChecked() if isinstance(field,QCheckBox) else field.currentText() if isinstance(field,QComboBox) else field.value()
        # Imported margins may have more precision than the spin box displays.
        if options['number_margin'] == self.displayed_margin:
            options['number_margin'] = self.original_options['number_margin']
        if not options['numbers']:
            for key in ('number_start', 'number_from', 'number_position', 'number_margin'):
                options[key] = self.original_options[key]
        if options == self.original_options:
            return self.initial
        return dict(self.initial, export_options=options)

    def refresh_summary(self,*_):
        if not hasattr(self,'summary'):return
        if self.approved_draft is not None:
            self.approved_draft = None
            self.status.setText('Layout changed. Review reduced images again before exporting.')
        enabled=self.fields['numbers'].isChecked()
        for key in ['number_start','number_from','number_position','number_margin']:self.fields[key].setEnabled(enabled)
        try:
            songs = count_label(len(self.initial['tracks']), 'song')
            pages = count_label(layout_plan(self.values())['total'], 'output page')
            self.summary.setText(f'{songs} · {pages}')
        except Exception as exc:self.summary.setText(str(exc))

    def validated_draft(self):
        if self.runner.job or self.preview_dialog is not None or not self.project_current():
            return None
        try:
            draft = self.values()
            validate_model(draft)
            layout_plan(draft)
            return draft
        except Exception as exc:
            warn(self, exc)
            return None

    def apply(self):
        draft = self.validated_draft()
        if draft is None:
            return False
        self.owner.apply_model(draft)
        if self.approved_draft == draft:
            self.owner.approved_model = self.approved_draft
        self.accept()
        return True

    def release_preview(self):
        if self.preview_storage is not None:
            self.preview_storage.cleanup()
            self.preview_storage = None

    def cleanup(self, *_):
        super().cleanup()
        if self.preview_dialog is not None:
            self.preview_dialog.reject()
        self.release_preview()

    def preview(self):
        snapshot = self.validated_draft()
        if snapshot is None:
            return

        def receive(result):
            if not self.project_current():
                return
            if snapshot != self.values():
                self.status.setText('Layout changed while rendering. Preview again.')
                return
            dialog = ExportPreview(self, result, snapshot)
            self.preview_dialog = dialog

            def finished(code):
                self.preview_dialog = None
                self.release_preview()
                if (code == QDialog.DialogCode.Accepted and dialog.reduced
                        and dialog.approve_button.isEnabled() and self.project_current() and snapshot == self.values()):
                    self.approved_draft = snapshot
                    self.status.setText('Quality reviewed. Choose Apply to keep these settings.')
                dialog.deleteLater()

            dialog.finished.connect(finished)
            dialog.setWindowModality(Qt.WindowModality.WindowModal)
            dialog.show()

        def release_unopened():
            # A successful preview keeps its files until the child dialog closes.
            if self.preview_dialog is None:
                self.release_preview()

        self.preview_storage = TemporaryDirectory(dir=self.session, prefix='preview-')
        if not self.launch('library_preview', receive, cleanup=release_unopened,
                           model=snapshot, preview_dir=self.preview_storage.name):
            self.release_preview()


def size_summary(before, after):
    if before == after:
        change = 'same size'
    else:
        direction = 'smaller' if after < before else 'larger'
        change = f'{abs(before-after)/before:.1%} {direction}'
    return f'Original {before/1024:,.0f} KB · {change}'


class ExportPreview(WorkerDialog):
    def __init__(self,owner,result,snapshot):
        super().__init__(owner,'Final PDF preview');self.resize(1100,780)
        self.session = owner.preview_storage.name
        self.count=result['pages'];self.page=0
        self.reduced=export_options(snapshot)['image_quality']!='Original'
        root=QVBoxLayout(self)
        before,after=result['original_size'],result['size']
        summary=f'{count_label(self.count)} · {after/1024:,.0f} KB'
        if self.reduced:summary+=' · '+size_summary(before,after)
        root.addWidget(label(summary,'muted'))
        row=QHBoxLayout();self.views=[]
        for title in (['Original quality','Selected quality'] if self.reduced else ['Final output']):
            pane=QVBoxLayout();pane.addWidget(label(title,'section'));view=ScoreView();pane.addWidget(view,1)
            bar=QHBoxLayout();bar.addWidget(button('−',lambda _,v=view:v.zoom(1/1.2),'quiet'));bar.addWidget(button('+',lambda _,v=view:v.zoom(1.2),'quiet'));bar.addWidget(button('Fit',view.fit,'quiet'));pane.addLayout(bar)
            self.views.append(view);row.addLayout(pane,1)
        root.addLayout(row,1);root.addWidget(self.status)
        actions=QHBoxLayout();actions.addWidget(button('← Previous',lambda:self.go(-1)));self.number=label('','muted');actions.addWidget(self.number)
        actions.addWidget(button('Next →',lambda:self.go(1)));actions.addStretch()
        if self.reduced:actions.addWidget(button('Close',self.reject,'quiet'))
        self.approve_button=button('Use this quality' if self.reduced else 'Done',self.accept,'primary');actions.addWidget(self.approve_button);root.addLayout(actions)
        self.render()

    def render(self):
        self.number.setText(f'{self.page + 1} / {self.count}')
        self.approve_button.setEnabled(False)
        self.status.setText('Rendering page…')
        for view in self.views:
            view.scene().clear()
        self.load_view(0)

    def load_view(self, index):
        def receive(result):
            view = self.views[index]
            view.scene().addPixmap(image_from_result(result))
            view.fit()
            if index + 1 < len(self.views):
                self.load_view(index + 1)
            else:
                self.status.clear()
                self.approve_button.setEnabled(True)

        self.launch('library_preview_page', receive, page=self.page, width=1000, height=1400,
                    original=self.reduced and index == 0)

    def go(self,delta):
        self.page=max(0,min(self.count-1,self.page+delta));self.render()
