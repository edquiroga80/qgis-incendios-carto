from pathlib import Path

from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .dialog import IncendiosDialog


class IncendiosCartoPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dialog = None

    def tr(self, text):
        return QCoreApplication.translate("IncendiosCarto", text)

    def initGui(self):
        icon = QIcon(str(Path(__file__).with_name("icon.svg")))
        self.action = QAction(icon, self.tr("Cartografía de incendios Sentinel-2"), self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu(self.tr("&Cartografía de incendios"), self.action)

    def unload(self):
        if self.action:
            self.iface.removeToolBarIcon(self.action)
            self.iface.removePluginMenu(self.tr("&Cartografía de incendios"), self.action)

    def run(self):
        if self.dialog is None:
            self.dialog = IncendiosDialog(self.iface)
        self.dialog.refresh_layers()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
