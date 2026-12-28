"""Complete native Qt application shell with persistent music workspaces."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QIcon, QColor, QPalette
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QMessageBox
from .qt_prepare import PrepareWindow, STYLE, show_text_details
from .qt_music import MusicWorkspace
from .qt_tools import PageTools, BatchWindow
from .core import open_pdf, read_pdf, PasswordNeeded, printing_allowed
from .ui_helpers import count_label, format_pdf_date

APP_STYLE=STYLE+'''
QTabWidget::pane { border: none; }
QTabBar::tab { background: #f7f4ed; color: #62675c; padding: 12px 20px; border-bottom: 1px solid #d9d7cc; }
QTabBar::tab:selected { color: #263f38; border-bottom: 2px solid #994128; background: #fffdf8; }
QListWidget, QPlainTextEdit { background: #fffdf8; border: 1px solid #d9d7cc; }
QListWidget::item { padding: 8px; }
QListWidget::item:selected { background: #e3ebe2; color: #263f38; }
QComboBox { background: #fffdf8; color: #263f38; border: 1px solid #d5d1c5; padding: 7px; }
QComboBox QAbstractItemView { background: #fffdf8; color: #263f38; selection-background-color: #2e6253; selection-color: #ffffff; }
'''


def configure_appearance(app):
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
    app.setWindowIcon(QIcon(str(base / 'assets/icon.png')))
    app.setStyle('Fusion')
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    palette=app.style().standardPalette()
    colors={
        'Window':'#f7f4ed', 'WindowText':'#263f38',
        'Base':'#fffdf8', 'AlternateBase':'#f3efe6', 'Text':'#263f38',
        'Button':'#fffdf8', 'ButtonText':'#263f38',
        'ToolTipBase':'#fffdf8', 'ToolTipText':'#263f38',
        'Highlight':'#2e6253', 'HighlightedText':'#ffffff',
        'PlaceholderText':'#686e64', 'Link':'#2e6253', 'LinkVisited':'#994128',
        'Light':'#ffffff', 'Midlight':'#eeece5', 'Mid':'#d5d1c5',
        'Dark':'#8b9d8f', 'Shadow':'#62675c', 'BrightText':'#ffffff',
        'Accent':'#2e6253',
    }
    for role,color in colors.items():
        palette.setColor(getattr(QPalette.ColorRole,role),QColor(color))
    for role in ('WindowText','Text','ButtonText'):
        palette.setColor(QPalette.ColorGroup.Disabled,getattr(QPalette.ColorRole,role),QColor('#96988e'))
    app.setPalette(palette)
    app.setStyleSheet(APP_STYLE)


class CantusWindow(QMainWindow):
    def __init__(self):
        super().__init__();self.runners=[];self.dialogs=[];self.closing=False
        self.reviewed = {}
        self.setWindowTitle('Cantus PDF');self.resize(1360,900);self.setMinimumSize(1100,780)
        self.tabs=QTabWidget();self.setCentralWidget(self.tabs)
        self.prepare=PrepareWindow(self);self.tabs.addTab(self.prepare,'Prepare PDF')
        self.music={kind:MusicWorkspace(self,kind) for kind in ('practice','service')}
        self.tabs.addTab(self.music['practice'],'PDF notes');self.tabs.addTab(self.music['service'],'Service collection')
        self.tabs.currentChanged.connect(self.tab_changed)
        self.build_menu()

    def build_menu(self):
        file=self.menuBar().addMenu('File')
        def action(menu,title,callback,shortcut=None):
            a=QAction(title,self);a.triggered.connect(callback)
            if shortcut:a.setShortcut(shortcut)
            menu.addAction(a);return a
        action(file,'Open…',self.open_current,QKeySequence.StandardKey.Open)
        action(file,'Save…',self.save_current,QKeySequence.StandardKey.Save)
        action(file,'Export PDF…',self.export_current)
        action(file,'Save verification report…',self.prepare.save_report)
        file.addSeparator();action(file,'Close',self.close,QKeySequence.StandardKey.Quit)
        workspace=self.menuBar().addMenu('Workspace')
        for index,title in enumerate(['Prepare PDF','PDF notes','Service collection']):
            action(workspace,title,lambda _,i=index:self.tabs.setCurrentIndex(i))
        action(workspace,'Current PDF → Notes',lambda:self.prepare.handoff())
        action(workspace,'Current PDF → Collection',lambda:self.prepare.handoff('service'))
        tools=self.menuBar().addMenu('Tools')
        action(tools,'PDF / security…',lambda:self.show_metadata(self.prepare.path))
        action(tools,'Batch printable copies…',lambda:self.open_batch())
        action(tools,'Join PDFs…',lambda:self.open_tool('join'))
        action(tools,'Split PDF…',lambda:self.open_tool('split'))
        help_menu=self.menuBar().addMenu('Help');action(help_menu,'About Cantus PDF',self.about)
        escape=QAction(self);escape.setShortcut(QKeySequence('Escape'));escape.triggered.connect(self.escape);self.addAction(escape)

    def acquire(self):
        if self.closing or self.active_task() is not None:
            return False
        for runner in self.runners:
            if runner.job and runner.rendering:
                runner.cancel()
                # Cancellation signals may have started a new job or closed the window.
                return (not self.closing and self.active_task() is None
                        and not any(r.job for r in self.runners))
        return True

    def tab_changed(self,index):
        for runner in self.runners:
            if runner.job and runner.rendering:runner.cancel()
        if index>0:self.music['practice' if index==1 else 'service'].render()

    def music_for(self,kind):
        self.tabs.setCurrentIndex(1 if kind=='practice' else 2);return self.music[kind]

    def open_current(self):
        self.prepare.choose_file() if self.tabs.currentIndex()==0 else self.tabs.currentWidget().choose_pdfs()

    def save_current(self):
        self.prepare.save() if self.tabs.currentIndex()==0 else self.tabs.currentWidget().save_project()

    def export_current(self):
        self.prepare.save() if self.tabs.currentIndex()==0 else self.tabs.currentWidget().export()

    def escape(self):
        current=self.tabs.currentWidget()
        if isinstance(current,MusicWorkspace):
            current.view.cancel_drag()
            current.placing=False;current.left.show();current.inspector.show()
        else:self.prepare.cancel()

    def track_dialog(self, dialog):
        """Close active dialogs before their workspace removes its temporary files."""
        self.dialogs.append(dialog)

        def forget():
            if dialog in self.dialogs:
                self.dialogs.remove(dialog)

        dialog.finished.connect(forget)

    def show_tool(self, dialog):
        self.track_dialog(dialog)
        dialog.finished.connect(dialog.deleteLater)
        dialog.show()
        return dialog

    def open_tool(self,mode):
        return self.show_tool(PageTools(self, mode))

    def open_batch(self,paths=()):
        return self.show_tool(BatchWindow(self, paths))

    def show_metadata(self,path):
        if not path:return
        path=Path(path);doc=None;close=False
        try:
            data=self.prepare.data if self.prepare.path==path and self.prepare.data is not None else read_pdf(path)
            if self.prepare.path==path and self.prepare.original is not None:doc=self.prepare.original
            else:doc=open_pdf(data);close=True
            metadata=doc.metadata or {};rect=doc[0].rect
            lines=[str(path.resolve()),f'{count_label(len(doc))} · {len(data):,} bytes',f'First page: {rect.width:g} × {rect.height:g} pt','',
                   'SECURITY & EXPORT','Encryption: '+str(metadata.get('encryption') or 'None'),
                   'High-quality printing: '+('Allowed' if printing_allowed(doc) else 'Restricted'),
                   'Export: printing enabled; security retained.' if printing_allowed(doc) else 'Export: printing enabled; encryption, opening password and other restrictions removed.','', 'DOCUMENT METADATA']
            for key,value in metadata.items():
                if key in ('creationDate','modDate'):value=format_pdf_date(value)
                lines.append(f'{key}: {value or "—"}')
        except PasswordNeeded:lines=[str(path),'Password-protected PDF. Unlock it through Open or Batch to inspect complete details.']
        except Exception as exc:lines=[str(exc)]
        finally:
            if close and doc is not None:doc.close()
        show_text_details(self, 'PDF / security details', '\n'.join(lines), 540)

    def about(self):
        QMessageBox.information(self,'Cantus PDF','Prepare music for the liturgy.\n\nPrepare, annotate and assemble PDFs locally on your computer. Originals stay unchanged.\n\nClean/Batch copies enable high-quality printing. Restricted copies lose encryption, opening passwords and other permission restrictions. Already-printable PDFs retain security. Valid opening passwords are required.\n\nOnly supported separate text overlays are removed. Scans and unsupported content remain unchanged. Review the output. Signed PDFs cannot be edited.\n\nKeep the editable .pcset project to retain private notes, reversible crops and collection structure.')

    def review_close(self, workspace):
        # Saving is asynchronous. Only carry consent for the edits just reviewed.
        reviewed = {**self.reviewed, workspace: workspace.revision}

        def resume():
            self.reviewed = reviewed
            try:
                self.close()
            finally:
                self.reviewed = {}

        workspace.guard(lambda: QTimer.singleShot(0, resume))

    def active_task(self):
        """Only one non-rendering task can hold the processing slot at a time."""
        if self.prepare.job:
            return self.prepare.job
        for runner in self.runners:
            if runner.job and not runner.rendering:
                return runner.job
        for dialog in self.dialogs:
            if isinstance(dialog, BatchWindow) and dialog.running:
                # A batch keeps its identity across files and password prompts.
                return dialog.snapshot
        return None

    def closeEvent(self,event):
        if not self.closing:
            task = self.active_task()
            if task is not None:
                answer=QMessageBox.question(self,'Cancel active work?','Cancel active tasks and close? Files already saved will be kept.')
                current = self.active_task()
                if answer != QMessageBox.StandardButton.Yes or (current is not None and current is not task):
                    event.ignore()
                    return
                self.prepare.cancel(quiet=True)
                for runner in self.runners:runner.cancel()
                for d in self.dialogs:
                    if isinstance(d,BatchWindow):d.cancel()
            for workspace in self.music.values():
                if (workspace.dirty or workspace.editing) and self.reviewed.get(workspace) != workspace.revision:
                    event.ignore()
                    self.review_close(workspace)
                    return
        self.closing=True
        for dialog in self.dialogs[:]:dialog.close()
        for workspace in self.music.values():workspace.shutdown()
        self.prepare.shutdown()
        event.accept()


def main():
    app=QApplication(sys.argv);app.setApplicationName('Cantus PDF');configure_appearance(app)
    window=CantusWindow();window.show()
    if '--startup-report' in sys.argv:
        report=Path(sys.argv[sys.argv.index('--startup-report')+1])
        def ready():
            window.repaint()
            report.write_text('ready')
            if '--exit-after-startup' in sys.argv:QTimer.singleShot(200,window.close)
        QTimer.singleShot(0,ready)
    result=app.exec()
    from shiboken6 import delete,isValid
    if isValid(window):delete(window)
    return result
