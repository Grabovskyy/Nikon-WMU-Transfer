"""Rysowanie kafelków z miniaturami w siatce."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..formatting import format_datetime, human_size
from . import theme
from .item_model import (
    DOWNLOADED_ROLE,
    INFO_ROLE,
    PROGRESS_ROLE,
    STATE_DOWNLOADING,
    STATE_FAILED,
    STATE_QUEUED,
    STATE_ROLE,
    THUMB_STATE_ROLE,
)

CELL_MARGIN = 5
CARD_PADDING = 8
TEXT_AREA = 44


class ThumbnailDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._thumb_width = 170

    def set_thumb_width(self, width: int) -> None:
        self._thumb_width = int(width)

    def cell_size(self) -> QSize:
        width = self._thumb_width + 2 * (CELL_MARGIN + CARD_PADDING)
        height = int(self._thumb_width * 0.75) + 2 * CELL_MARGIN + CARD_PADDING + TEXT_AREA + CARD_PADDING
        return QSize(width, height)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return self.cell_size()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        info = index.data(INFO_ROLE)
        if info is None:
            return
        c = theme.colors()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        card = QRectF(option.rect).adjusted(CELL_MARGIN, CELL_MARGIN, -CELL_MARGIN, -CELL_MARGIN)
        card_path = QPainterPath()
        card_path.addRoundedRect(card, 10, 10)
        painter.fillPath(card_path, QColor(c["card_hover"] if hovered else c["card"]))
        if selected:
            tint = QColor(c["accent"])
            tint.setAlpha(40)
            painter.fillPath(card_path, tint)
            painter.setPen(QPen(QColor(c["accent"]), 2))
        else:
            painter.setPen(QPen(QColor(c["border"]), 1))
        painter.drawPath(card_path)

        image_width = card.width() - 2 * CARD_PADDING
        image_rect = QRectF(card.left() + CARD_PADDING, card.top() + CARD_PADDING, image_width, image_width * 0.75)
        image_path = QPainterPath()
        image_path.addRoundedRect(image_rect, 6, 6)
        painter.fillPath(image_path, QColor(c["thumb_bg"]))

        pixmap = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            size = pixmap.size()
            scale = min(image_rect.width() / size.width(), image_rect.height() / size.height())
            w = size.width() * scale
            h = size.height() * scale
            target = QRectF(
                image_rect.center().x() - w / 2,
                image_rect.center().y() - h / 2,
                w,
                h,
            )
            painter.save()
            painter.setClipPath(image_path)
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
            painter.restore()
        else:
            thumb_state = index.data(THUMB_STATE_ROLE)
            placeholder_font = QFont(option.font)
            placeholder_font.setPointSizeF(max(9.0, option.font.pointSizeF() * 1.6))
            placeholder_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(placeholder_font)
            painter.setPen(QColor(c["subtext"]))
            text = info.kind if thumb_state == "none" else "…"
            if info.kind == "MOV" and thumb_state == "none":
                text = "▶ MOV"
            painter.drawText(image_rect, Qt.AlignmentFlag.AlignCenter, text)

        self._draw_kind_badge(painter, option, image_rect, info.kind)

        if index.data(DOWNLOADED_ROLE):
            self._draw_downloaded_badge(painter, image_rect, c)

        state = index.data(STATE_ROLE)
        if state == STATE_DOWNLOADING:
            self._draw_progress(painter, image_rect, float(index.data(PROGRESS_ROLE) or 0.0), c)
        elif state == STATE_QUEUED:
            self._draw_pill(painter, option, image_rect, "W kolejce", QColor(0, 0, 0, 170), QColor("#ffffff"))
        elif state == STATE_FAILED:
            self._draw_pill(painter, option, image_rect, "Błąd", QColor(c["danger"]), QColor("#ffffff"))

        text_top = image_rect.bottom() + 6
        name_font = QFont(option.font)
        name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor(c["text"]))
        name_metrics = QFontMetrics(name_font)
        name_rect = QRectF(image_rect.left(), text_top, image_rect.width(), name_metrics.height())
        painter.drawText(
            name_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            name_metrics.elidedText(info.filename, Qt.TextElideMode.ElideMiddle, int(name_rect.width())),
        )

        meta_font = QFont(option.font)
        meta_font.setPointSizeF(max(7.0, option.font.pointSizeF() * 0.88))
        painter.setFont(meta_font)
        painter.setPen(QColor(c["subtext"]))
        meta_metrics = QFontMetrics(meta_font)
        meta_rect = QRectF(image_rect.left(), name_rect.bottom() + 2, image_rect.width(), meta_metrics.height())
        meta = f"{format_datetime(info.capture_dt)} · {human_size(info.compressed_size)}"
        painter.drawText(
            meta_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta_metrics.elidedText(meta, Qt.TextElideMode.ElideRight, int(meta_rect.width())),
        )
        painter.restore()

    @staticmethod
    def _draw_kind_badge(painter: QPainter, option: QStyleOptionViewItem, image_rect: QRectF, kind: str) -> None:
        font = QFont(option.font)
        font.setPointSizeF(max(7.0, option.font.pointSizeF() * 0.78))
        font.setWeight(QFont.Weight.Bold)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(kind) + 12
        height = metrics.height() + 4
        rect = QRectF(image_rect.left() + 6, image_rect.top() + 6, width, height)
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        painter.fillPath(path, QColor(theme.KIND_COLORS.get(kind, theme.KIND_COLORS["INNE"])))
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, kind)

    @staticmethod
    def _draw_downloaded_badge(painter: QPainter, image_rect: QRectF, c: dict) -> None:
        radius = 11.0
        center = QPointF(image_rect.right() - radius - 6, image_rect.top() + radius + 6)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
        painter.setBrush(QColor(c["success"]))
        painter.drawEllipse(center, radius, radius)
        check = QPainterPath()
        check.moveTo(center.x() - 5, center.y() + 0.5)
        check.lineTo(center.x() - 1.5, center.y() + 4)
        check.lineTo(center.x() + 5, center.y() - 3.5)
        pen = QPen(QColor("#ffffff"), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(check)

    @staticmethod
    def _draw_progress(painter: QPainter, image_rect: QRectF, fraction: float, c: dict) -> None:
        bar = QRectF(image_rect.left() + 8, image_rect.bottom() - 14, image_rect.width() - 16, 6)
        back = QPainterPath()
        back.addRoundedRect(bar, 3, 3)
        painter.fillPath(back, QColor(0, 0, 0, 160))
        if fraction > 0:
            filled = QRectF(bar.left(), bar.top(), max(6.0, bar.width() * fraction), bar.height())
            front = QPainterPath()
            front.addRoundedRect(filled, 3, 3)
            painter.fillPath(front, QColor(c["accent"]))

    @staticmethod
    def _draw_pill(
        painter: QPainter,
        option: QStyleOptionViewItem,
        image_rect: QRectF,
        text: str,
        background: QColor,
        foreground: QColor,
    ) -> None:
        font = QFont(option.font)
        font.setPointSizeF(max(7.0, option.font.pointSizeF() * 0.82))
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 14
        height = metrics.height() + 4
        rect = QRectF(image_rect.left() + 6, image_rect.bottom() - height - 6, width, height)
        path = QPainterPath()
        path.addRoundedRect(rect, height / 2, height / 2)
        painter.fillPath(path, background)
        painter.setFont(font)
        painter.setPen(foreground)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
