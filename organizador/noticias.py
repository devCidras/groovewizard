"""The Radar's news cards. Each story gets a record sleeve drawn here: no picture is downloaded from any site."""
import html
import math
import time
import zlib
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from .i18n import t
from .theme import C

GAP, PAD, SLEEVE, DISC = 12, 13, 108, 18  # DISC: how far the record sticks out of its sleeve
CARD_HEIGHT, CARD_WIDTH = 146, 430
# sleeve, ink and label colours per source
COLOURS = {"Mixmag": ("#F2836B", "#4A1A1C", "#FFE3B8"), "DJ Mag": ("#A697EF", "#403962", "#D5F9C9"),
           "Rádio Oxigénio": ("#62C9C3", "#12454A", "#FFF1C9"), "Digital DJ Tips": ("#F0B954", "#543509", "#FFF8E4")}


def colours(source):
    return COLOURS.get(source) or [*COLOURS.values()][zlib.crc32(source.encode("utf-8")) % len(COLOURS)]


def age(timestamp, now=None):
    """Short and relative for this week, then the date."""
    if not timestamp:
        return ""
    now = time.time() if now is None else now
    seconds = max(0, now - timestamp)
    days = (datetime.fromtimestamp(now).date() - datetime.fromtimestamp(timestamp).date()).days
    if seconds < 60:
        return t("dj.ago.now")
    if seconds < 3600:
        return t("dj.ago.min", n=int(seconds // 60))
    if days < 1 or seconds < 6 * 3600:
        return t("dj.ago.h", n=int(seconds // 3600))
    if days == 1:
        return t("dj.ago.yesterday")
    if days < 7:
        return t("dj.ago.d", n=days)
    return datetime.fromtimestamp(timestamp).strftime("%d/%m/%Y")


@dataclass(frozen=True)
class Card:
    url: str
    title: str
    summary: str
    source: str
    when: str
    note: str = ""  # the user's own tracks by an artist in the story


def paint_sleeve(p, rect, url, source, pulled=0):
    """A record in a sleeve. The source picks the colours and the address picks the pattern, so a story keeps its cover."""
    base, ink, spot = (QColor(c) for c in colours(source))
    seed = zlib.crc32(url.encode("utf-8"))
    kind, vary = seed % 4, seed >> 8
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    disc = rect.adjusted(DISC + 5, 5, DISC - 5, -5).translated(pulled, 0)
    p.setPen(QPen(QColor("#656A82"), 1))
    p.setBrush(QColor("#0C0E14"))
    p.drawEllipse(disc)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#383C50"), 1))
    for inset in (4, 8, 12, 16):
        p.drawEllipse(disc.adjusted(inset, inset, -inset, -inset))
    shape = QPainterPath()
    shape.addRoundedRect(rect, 6, 6)
    p.setClipPath(shape)
    p.fillRect(rect, base)
    size = rect.width()
    if kind == 0:  # grooves from one corner
        corner = (rect.topRight(), rect.bottomRight(), rect.bottomLeft())[vary % 3]
        p.setPen(QPen(ink, 2.5))
        for radius in range(12, int(size * 1.35), 9):
            p.drawEllipse(corner, radius, radius)
    elif kind == 1:  # equaliser
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        step = size / 9
        for i in range(9):
            height = size * (.18 + .52 * ((vary >> i * 2 & 7) / 7))
            p.drawRoundedRect(QRectF(rect.left() + i * step + 2, rect.bottom() - height, step - 4, height + 8), 3, 3)
    elif kind == 2:  # sunset
        centre = QPointF(rect.left() + size * (.42 + .16 * (vary % 3) / 2), rect.top() + size * .56)
        p.setPen(Qt.NoPen)
        p.setBrush(spot)
        p.drawEllipse(centre, size * .31, size * .31)
        for i in range(6):
            p.fillRect(QRectF(rect.left(), centre.y() + i * 9, size, 2 + i * 1.3), ink)
    else:  # sound waves
        p.setPen(QPen(ink, 2.5))
        for line in range(9):
            wave = QPainterPath()
            for x in range(0, int(size) + 5, 4):
                swell = math.exp(-((x / size - .3 - .4 * (vary % 5) / 4) * 3.2) ** 2)
                point = QPointF(rect.left() + x, rect.top() + size * .24 + line * 10
                                - swell * 15 * math.sin(x / size * 9 + line * .5 + vary % 7))
                wave.lineTo(point) if x else wave.moveTo(point)
            p.drawPath(wave)
    p.fillRect(QRectF(rect.left() + 10, rect.top() + 10, 20, 5), spot)
    p.restore()


def paint_text(p, rect, text, font, colour, max_lines):
    """Wrap text, end the last line with "…" when it does not fit, and return the height used."""
    metrics = QFontMetrics(font)
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    starts = []
    layout.beginLayout()
    while len(starts) <= max_lines and (line := layout.createLine()).isValid():
        line.setLineWidth(rect.width())
        starts.append(line.textStart())
    layout.endLayout()
    p.setFont(font)
    p.setPen(QColor(colour))
    shown = min(len(starts), max_lines)
    for i in range(shown):
        last = i == shown - 1
        part = text[starts[i]:] if last else text[starts[i]:starts[i + 1]]
        if last:
            part = metrics.elidedText(part, Qt.ElideRight, rect.width())
        p.drawText(QRect(rect.left(), rect.top() + i * metrics.lineSpacing(), rect.width(), metrics.height()),
                   Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, part.rstrip())
    return shown * metrics.lineSpacing()


def sized(font, pixels, weight=QFont.Normal):
    font = QFont(font)
    font.setPixelSize(pixels)
    font.setWeight(weight)
    return font


class CardPainter(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, p, option, index):
        view = self.parent()
        card = view.cards[index.row()]
        box = view.card_rect(index)
        hover = bool(option.state & QStyle.State_MouseOver)
        focus = index == view.currentIndex() and view.hasFocus()
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C["accent"] if focus else "#5A6180" if hover else C["border"]), 2 if focus else 1))
        p.setBrush(QColor("#222638" if hover else C["card"]))
        p.drawRoundedRect(QRectF(box).adjusted(1, 1, -1, -1), 12, 12)
        paint_sleeve(p, QRectF(box.left() + PAD, box.top() + (box.height() - SLEEVE) / 2, SLEEVE, SLEEVE),
                     card.url, card.source, 7 if hover else 0)
        area = view.text_rect(index)
        bold = sized(option.font, 12, QFont.DemiBold)
        width = min(QFontMetrics(bold).horizontalAdvance(card.source), area.width())
        p.setFont(bold)
        p.setPen(QColor(colours(card.source)[0]))
        p.drawText(QRect(area.left(), area.top(), width, 18), Qt.AlignLeft | Qt.AlignVCenter, card.source)
        p.setFont(sized(option.font, 12))
        p.setPen(QColor(C["fg_muted"]))
        if card.when:
            p.drawText(QRect(area.left() + width, area.top(), area.width() - width, 18),
                       Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, "  ·  " + card.when)
        note = view.note_rect(index)
        bottom = note.top() - 4 if card.note else area.bottom()
        y = area.top() + 20
        y += paint_text(p, QRect(area.left(), y, area.width(), 0), card.title, sized(option.font, 15, QFont.DemiBold),
                        C["fg"], 3) + 3
        small = sized(option.font, 13)
        lines = (bottom - y) // QFontMetrics(small).lineSpacing()
        if card.summary and lines > 0:
            paint_text(p, QRect(area.left(), y, area.width(), 0), card.summary, small, C["fg_muted"], min(lines, 3))
        if card.note:
            over = hover and note.contains(view.pointer)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent_hover"] if over else C["accent"]))
            p.drawRoundedRect(note, 12, 12)
            p.setFont(bold)
            p.setPen(QColor(C["on_accent"]))
            p.drawText(note.adjusted(10, 0, -10, 0), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
                       QFontMetrics(bold).elidedText(card.note, Qt.ElideRight, note.width() - 20))
        p.restore()


class NewsCards(QListWidget):
    """A grid of stories. A click or Enter opens the story, the green label opens the user's tracks by that artist."""
    opened = Signal(int)
    tracks_wanted = Signal(int)
    menu_wanted = Signal(int, object)

    def __init__(self):
        super().__init__(objectName="news")
        self.cards = []
        self.pointer = QPointF().toPoint()
        self.setAccessibleName(t("dj.news"))
        self.setItemDelegate(CardPainter(self))
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)  # its coming and going would change the columns
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.verticalScrollBar().setSingleStep(40)
        self.setMouseTracking(True)
        self.clicked.connect(self._clicked)

    def show_cards(self, cards, current):
        position = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.clear()
        self.cards = cards
        for card in cards:
            item = QListWidgetItem(card.title, self)
            item.setData(Qt.AccessibleTextRole, ". ".join(v for v in (card.title, card.source, card.when, card.note) if v))
            text = "<br><br>".join(html.escape(v) for v in (card.title, card.summary, card.note) if v)
            item.setToolTip(f"<qt>{text}</qt>")
        self.setCurrentRow(current)
        self.blockSignals(False)
        self.doItemsLayout()
        self.verticalScrollBar().setValue(position)

    def resizeEvent(self, event):
        width = self.viewport().width() - 1
        self.setGridSize(QSize(width // max(1, width // CARD_WIDTH), CARD_HEIGHT + GAP))
        super().resizeEvent(event)

    def card_rect(self, index):
        return QRect(self.visualRect(index).topLeft(), self.gridSize()).adjusted(0, 0, -GAP, -GAP)

    def text_rect(self, index):
        return self.card_rect(index).adjusted(PAD + SLEEVE + DISC + PAD, PAD, -PAD, -PAD)

    def note_rect(self, index):
        area, note = self.text_rect(index), self.cards[index.row()].note
        width = QFontMetrics(sized(self.font(), 12, QFont.DemiBold)).horizontalAdvance(note) + 22
        return QRect(area.left(), area.bottom() - 23, min(width, area.width()), 24) if note else QRect()

    def _clicked(self, index):
        if self.note_rect(index).contains(self.pointer):
            self.tracks_wanted.emit(index.row())
        elif self.card_rect(index).contains(self.pointer):
            self.opened.emit(index.row())

    def viewportEvent(self, event):
        if event.type() in (QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            self.pointer = event.position().toPoint()
            index = self.indexAt(self.pointer)
            inside = index.isValid() and self.card_rect(index).contains(self.pointer)
            self.viewport().setCursor(Qt.PointingHandCursor if inside else Qt.ArrowCursor)
            if inside:
                self.update(index)
        return super().viewportEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.opened.emit(self.currentRow())
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        keyboard = event.reason() == QContextMenuEvent.Keyboard
        index = self.currentIndex() if keyboard else self.indexAt(event.pos())
        if index.isValid():
            self.menu_wanted.emit(index.row(), self.viewport().mapToGlobal(self.card_rect(index).center()) if keyboard
                                  else event.globalPos())
