import math

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import QSizePolicy, QWidget


C_BG = QColor("#1e1e2e")
C_TRACK = QColor("#313244")
C_TRACK_BD = QColor("#585b70")
C_SEG_EVEN = QColor("#2a2a3e")
C_SEG_ODD = QColor("#25253a")
C_SEG_BD = QColor("#6c7086")
C_FORKLIFT = QColor("#89b4fa")
C_FORKLIFT_L = QColor("#cba6f7")
C_SPEED_TXT = QColor("#f38ba8")
C_STACK_BG = QColor("#313244")
C_STACK_FILL = QColor("#a6e3a1")
C_STACK_BD = QColor("#585b70")
C_BUF_BG = QColor("#313244")
C_BUF_FILL = QColor("#fab387")
C_BUF_FULL = QColor("#f38ba8")
C_BUF_BD = QColor("#585b70")
C_CRANE_IDLE = QColor("#6c7086")
C_CRANE_BUSY = QColor("#a6e3a1")
C_CRANE_BD = QColor("#cdd6f4")
C_LABEL = QColor("#cdd6f4")
C_SUBLABEL = QColor("#9399b2")
C_WHITE = QColor("#cdd6f4")
C_ARROW = QColor("#89dceb")


class AnimationWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(600, 320)

        self._segments = []
        self._num_containers = 10
        self._buffer_capacity = 2

        self._sim_time = 0.0
        self._forklift_state = "idle"
        self._speed = 0.0
        self._loaded = False
        self._segment_index = -1
        self._segment_frac = 0.0
        self._stack_remaining = 10
        self._buffer_level = 0
        self._crane_busy = False
        self._crane_lifts = 0

        self._anim_frac = 0.0
        self._target_frac = 0.0
        self._anim_seg = -1

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def reset(self, segments, num_containers, buffer_capacity):
        self._segments = segments
        self._num_containers = num_containers
        self._buffer_capacity = buffer_capacity
        self._stack_remaining = num_containers
        self._buffer_level = 0
        self._crane_busy = False
        self._crane_lifts = 0
        self._sim_time = 0.0
        self._forklift_state = "idle"
        self._speed = 0.0
        self._loaded = False
        self._segment_index = -1
        self._segment_frac = 0.0
        self._anim_frac = 0.0
        self._anim_seg = -1
        self.update()

    def update_state(self, d: dict):
        self._sim_time = d.get("sim_time", self._sim_time)
        self._forklift_state = d.get("forklift_state", self._forklift_state)
        self._speed = d.get("speed", self._speed)
        self._loaded = d.get("loaded", self._loaded)
        self._segment_index = d.get("segment_index", self._segment_index)
        self._target_frac = d.get("segment_frac", self._target_frac)
        self._stack_remaining = d.get("stack_remaining", self._stack_remaining)
        self._buffer_level = d.get("buffer_level", self._buffer_level)
        self._crane_busy = d.get("crane_busy", self._crane_busy)
        self._crane_lifts = d.get("crane_lifts", self._crane_lifts)

        if self._segment_index != self._anim_seg:
            self._anim_seg = self._segment_index
            self._anim_frac = self._target_frac
        self.update()

    def _tick(self):
        diff = self._target_frac - self._anim_frac
        if abs(diff) > 0.002:
            self._anim_frac += diff * 0.18
            self.update()

    def _layout(self):
        width = self.width()
        height = self.height()
        pad = 14

        info_h = 48
        track_y = pad + info_h + 10
        track_h = max(int(height * 0.30), 72)
        track_top = track_y
        track_bottom = track_y + track_h

        stack_w = max(int(width * 0.13), 80)
        stack_x = pad
        stack_y = track_top
        stack_h = track_h

        crane_w = max(int(width * 0.11), 68)
        crane_x = width - pad - crane_w
        crane_y = track_top
        crane_h = track_h

        buf_gap = 10
        buf_w = max(int(width * 0.11), 68)
        buf_x = crane_x - buf_gap - buf_w
        buf_y = track_top
        buf_h = track_h

        seg_x0 = stack_x + stack_w + 8
        seg_x1 = buf_x - 8
        seg_y = track_top
        seg_h = track_h

        return dict(
            W=width,
            H=height,
            pad=pad,
            info_h=info_h,
            track_top=track_top,
            track_bottom=track_bottom,
            track_h=track_h,
            stack_x=stack_x,
            stack_y=stack_y,
            stack_w=stack_w,
            stack_h=stack_h,
            crane_x=crane_x,
            crane_y=crane_y,
            crane_w=crane_w,
            crane_h=crane_h,
            buf_x=buf_x,
            buf_y=buf_y,
            buf_w=buf_w,
            buf_h=buf_h,
            buf_gap=buf_gap,
            seg_x0=seg_x0,
            seg_x1=seg_x1,
            seg_y=seg_y,
            seg_h=seg_h,
        )

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        layout = self._layout()

        self._draw_bg(painter, layout)
        self._draw_info_bar(painter, layout)
        self._draw_stack(painter, layout)
        self._draw_segments(painter, layout)
        self._draw_crane(painter, layout)
        self._draw_buffer(painter, layout)
        self._draw_forklift(painter, layout)
        self._draw_arrows(painter, layout)

    def _draw_bg(self, painter, layout):
        painter.fillRect(0, 0, layout["W"], layout["H"], C_BG)

    def _draw_info_bar(self, painter, layout):
        y = layout["pad"]
        font_title = QFont("Consolas", 9, QFont.Bold)
        font_val = QFont("Consolas", 10, QFont.Bold)

        items = [
            ("TIME", f"{self._sim_time:.1f} s"),
            ("STATE", self._forklift_state.upper()),
            ("SPEED", f"{self._speed:.2f} m/s"),
            ("LOAD", "LOADED" if self._loaded else "EMPTY"),
        ]

        cell_w = layout["W"] // len(items)
        for i, (label, value) in enumerate(items):
            painter.setFont(font_title)
            painter.setPen(C_SUBLABEL)
            painter.drawText(
                QRectF(i * cell_w, y, cell_w, 20),
                Qt.AlignHCenter | Qt.AlignVCenter,
                label,
            )

            painter.setFont(font_val)
            color = C_SPEED_TXT if label == "SPEED" else C_WHITE
            if label == "STATE":
                color = self._state_color(self._forklift_state)
            elif label == "LOAD":
                color = C_FORKLIFT_L if self._loaded else C_FORKLIFT
            painter.setPen(color)
            painter.drawText(
                QRectF(i * cell_w, y + 20, cell_w, 24),
                Qt.AlignHCenter | Qt.AlignVCenter,
                value,
            )

    def _state_color(self, state):
        mapping = {
            "idle": QColor("#6c7086"),
            "loading": QColor("#a6e3a1"),
            "laden travelling": QColor("#89b4fa"),
            "unloading": QColor("#fab387"),
            "waiting for crane": QColor("#f38ba8"),
            "empty travelling": QColor("#89dceb"),
            "charging": QColor("#f9e2af"),
        }
        return mapping.get(state, C_WHITE)

    def _draw_stack(self, painter, layout):
        x, y, w, h = (
            layout["stack_x"],
            layout["stack_y"],
            layout["stack_w"],
            layout["stack_h"],
        )

        painter.setPen(QPen(C_STACK_BD, 1.5))
        painter.setBrush(C_STACK_BG)
        painter.drawRoundedRect(QRectF(x, y, w, h), 6, 6)

        frac = (
            self._stack_remaining / self._num_containers
            if self._num_containers > 0
            else 0
        )
        bar_h = int((h - 28) * frac)
        bar_y = y + (h - 28) - bar_h
        grad = QLinearGradient(x, bar_y, x, bar_y + bar_h)
        grad.setColorAt(0.0, C_STACK_FILL.lighter(130))
        grad.setColorAt(1.0, C_STACK_FILL)
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.NoPen)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(x + 2, y + 2, w - 4, h - 4), 5, 5)
        painter.setClipPath(clip_path)
        painter.drawRect(QRectF(x + 2, bar_y, w - 4, bar_h))
        painter.setClipping(False)

        font = QFont("Consolas", 8, QFont.Bold)
        painter.setFont(font)
        painter.setPen(C_LABEL)
        painter.drawText(
            QRectF(x, y + h - 22, w, 20),
            Qt.AlignHCenter | Qt.AlignVCenter,
            "STACK",
        )
        font2 = QFont("Consolas", 11, QFont.Bold)
        painter.setFont(font2)
        painter.setPen(C_WHITE)
        painter.drawText(
            QRectF(x, y + 4, w, 28),
            Qt.AlignHCenter | Qt.AlignVCenter,
            f"{self._stack_remaining}/{self._num_containers}",
        )

    def _draw_segments(self, painter, layout):
        segs = self._segments
        if not segs:
            return

        x0 = layout["seg_x0"]
        x1 = layout["seg_x1"]
        y = layout["seg_y"]
        h = layout["seg_h"]
        total_dist = sum(segment.distance for segment in segs)
        total_w = x1 - x0

        font_name = QFont("Consolas", 7, QFont.Bold)
        font_node = QFont("Consolas", 7, QFont.Bold)
        font_dist = QFont("Consolas", 7)

        seg_colors = [C_SEG_EVEN, C_SEG_ODD]
        sx = x0
        for i, segment in enumerate(segs):
            sw = (segment.distance / total_dist) * total_w
            color = seg_colors[i % 2]
            painter.setBrush(color)
            painter.setPen(QPen(C_SEG_BD, 1))
            painter.drawRect(QRectF(sx, y, sw, h))

            painter.setFont(font_name)
            painter.setPen(C_LABEL)
            painter.drawText(
                QRectF(sx + 2, y + 4, sw - 4, 18),
                Qt.AlignHCenter | Qt.AlignVCenter,
                segment.name,
            )

            painter.setFont(font_node)
            painter.setPen(C_LABEL)
            painter.drawText(
                QRectF(sx + 2, y + h + 2, sw - 4, 16),
                Qt.AlignHCenter | Qt.AlignVCenter,
                f"Road node {segment.name}",
            )

            painter.setFont(font_dist)
            painter.setPen(C_SUBLABEL)
            painter.drawText(
                QRectF(sx + 2, y + h - 20, sw - 4, 18),
                Qt.AlignHCenter | Qt.AlignVCenter,
                f"{segment.distance:.0f}m",
            )

            mid_y = y + h // 2 - 8
            painter.drawText(
                QRectF(sx + 2, mid_y, sw - 4, 16),
                Qt.AlignHCenter | Qt.AlignVCenter,
                f"E {segment.speed_limit_empty:.1f} / L {segment.speed_limit_loaded:.1f}",
            )

            sx += sw

    def _draw_crane(self, painter, layout):
        x, y, w, h = (
            layout["crane_x"],
            layout["crane_y"],
            layout["crane_w"],
            layout["crane_h"],
        )
        color = C_CRANE_BUSY if self._crane_busy else C_CRANE_IDLE

        painter.setPen(QPen(C_CRANE_BD, 1.5))
        painter.setBrush(color.darker(150))
        painter.drawRoundedRect(QRectF(x, y, w, h), 6, 6)

        mid_x = x + w // 2
        tower_w = 6
        painter.setBrush(color)
        painter.setPen(Qt.NoPen)
        painter.drawRect(QRectF(mid_x - tower_w // 2, y + 8, tower_w, h // 2))
        painter.drawRect(QRectF(x + 8, y + 8, w - 16, 5))

        font = QFont("Consolas", 8, QFont.Bold)
        painter.setFont(font)
        painter.setPen(C_WHITE)
        status = "BUSY" if self._crane_busy else "IDLE"
        painter.drawText(
            QRectF(x, y + h // 2 + 4, w, 20),
            Qt.AlignHCenter | Qt.AlignVCenter,
            f"CRANE\n{status}",
        )

        font2 = QFont("Consolas", 8)
        painter.setFont(font2)
        painter.setPen(C_SUBLABEL)
        painter.drawText(
            QRectF(x, y + h - 22, w, 20),
            Qt.AlignHCenter | Qt.AlignVCenter,
            f"lift:{self._crane_lifts}",
        )

    def _draw_buffer(self, painter, layout):
        x, y, w, h = layout["buf_x"], layout["buf_y"], layout["buf_w"], layout["buf_h"]
        cap = max(self._buffer_capacity, 1)
        level = self._buffer_level

        fill_color = C_BUF_FULL if level >= cap else C_BUF_FILL

        painter.setPen(QPen(C_BUF_BD, 1.5))
        painter.setBrush(C_BUF_BG)
        painter.drawRoundedRect(QRectF(x, y, w, h), 6, 6)

        slot_pad = 6
        slot_h = max(int((h - slot_pad * (cap + 1)) / cap), 6)
        for i in range(cap):
            sy = y + h - slot_pad - (i + 1) * slot_h - i * slot_pad
            filled = i < level
            color = fill_color if filled else QColor("#3a3a55")
            painter.setBrush(color)
            painter.setPen(QPen(C_BUF_BD, 0.8))
            painter.drawRoundedRect(
                QRectF(x + slot_pad, sy, w - slot_pad * 2, slot_h),
                3,
                3,
            )

        font = QFont("Consolas", 8, QFont.Bold)
        painter.setFont(font)
        painter.setPen(C_LABEL)
        painter.drawText(
            QRectF(x, y + 2, w, 18),
            Qt.AlignHCenter | Qt.AlignVCenter,
            "BUFFER",
        )
        font2 = QFont("Consolas", 9, QFont.Bold)
        painter.setFont(font2)
        painter.setPen(C_WHITE)
        painter.drawText(
            QRectF(x, y + 18, w, 18),
            Qt.AlignHCenter | Qt.AlignVCenter,
            f"{level}/{cap}",
        )

        arrow_x0 = x + w
        arrow_x1 = layout["crane_x"]
        arrow_y = y + h // 2
        painter.setPen(QPen(C_ARROW, 2.0))
        painter.drawLine(int(arrow_x0), int(arrow_y), int(arrow_x1), int(arrow_y))

        aw, ah = 7, 5
        painter.setBrush(C_ARROW)
        painter.setPen(Qt.NoPen)
        tip = QPointF(arrow_x1, arrow_y)
        pts = [
            tip,
            QPointF(arrow_x1 - aw, arrow_y - ah),
            QPointF(arrow_x1 - aw, arrow_y + ah),
        ]
        path = QPainterPath()
        path.moveTo(pts[0])
        path.lineTo(pts[1])
        path.lineTo(pts[2])
        path.closeSubpath()
        painter.drawPath(path)

    def _draw_forklift(self, painter, layout):
        segs = self._segments
        if not segs:
            return

        total_dist = sum(segment.distance for segment in segs)
        x0, x1 = layout["seg_x0"], layout["seg_x1"]
        total_w = x1 - x0
        mid_y = layout["seg_y"] + layout["seg_h"] // 2

        state = self._forklift_state

        if state in ("idle", "loading"):
            px, py = layout["stack_x"] + layout["stack_w"] // 2, mid_y
        elif state in ("waiting for crane", "unloading"):
            px, py = layout["buf_x"] + layout["buf_w"] // 2, mid_y
        elif state == "charging":
            px, py = layout["stack_x"] + layout["stack_w"] // 2 - 10, mid_y
        elif state in ("laden travelling", "empty travelling"):
            idx = self._anim_seg
            frac = self._anim_frac
            if idx < 0 or idx >= len(segs):
                return

            dist_before = sum(segs[j].distance for j in range(idx))
            seg_start_x = x0 + (dist_before / total_dist) * total_w
            seg_w = (segs[idx].distance / total_dist) * total_w

            if state == "laden travelling":
                px = seg_start_x + frac * seg_w
            else:
                px = seg_start_x + (1.0 - frac) * seg_w
            py = mid_y
        else:
            return

        color = C_FORKLIFT_L if self._loaded else C_FORKLIFT
        r = 14

        painter.setBrush(QColor(0, 0, 0, 60))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(px + 2, py + 2), r, r * 0.55)

        grad = QLinearGradient(px - r, py - r, px + r, py + r)
        grad.setColorAt(0.0, color.lighter(140))
        grad.setColorAt(1.0, color)
        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(color.darker(140), 1.5))
        painter.drawEllipse(QPointF(px, py), r, r)

        if self._loaded:
            painter.setBrush(QColor("#f9e2af"))
            painter.setPen(QPen(QColor("#e6b800"), 1))
            painter.drawRect(QRectF(px - 5, py - r - 10, 10, 8))

        if self._speed > 0.05:
            painter.setFont(QFont("Consolas", 8, QFont.Bold))
            painter.setPen(C_SPEED_TXT)
            painter.drawText(
                QRectF(px - 25, py + r + 2, 50, 16),
                Qt.AlignHCenter | Qt.AlignVCenter,
                f"{self._speed:.2f} m/s",
            )

    def _draw_arrows(self, painter, layout):
        if not self._segments:
            return
        y_top = layout["seg_y"] - 12
        x0, x1 = layout["seg_x0"], layout["seg_x1"]

        painter.setPen(QPen(C_ARROW, 1.2))
        painter.setFont(QFont("Consolas", 7))
        painter.setPen(C_SUBLABEL)
        painter.drawText(QRectF(x0, y_top - 2, x1 - x0, 14), Qt.AlignLeft, "empty return")
        painter.drawText(
            QRectF(x0, y_top - 2, x1 - x0, 14),
            Qt.AlignRight,
            "loaded outbound",
        )
