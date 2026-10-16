"""
Lightweight Native Desktop GUI Viewer for Mock Robot Platforms.
Uses standard library Tkinter to render 2D kinematic visualizations:
- 2-link planar manipulator arm (side view with shoulder & elbow bending)
- 2-wheel parallel differential drive mobile robot (top-down |--| chassis & heading)
- Live telemetry badges (Battery, Current, Fault, Emergency Stop)
"""

import os
import sys
import math
import time
import logging
import threading
from typing import Optional
from .base import BaseRobot

logger = logging.getLogger("RobotGuiViewer")


class RobotGuiViewer:
    """Non-blocking Tkinter visual window observing robot state."""

    def __init__(self, robot: BaseRobot):
        self.robot = robot
        self.root = None
        self.canvas = None
        self.is_running = False
        self._thread: Optional[threading.Thread] = None
        self.path_trail = []
        self.mobile_trail = []

    def start(self):
        """Starts the Tkinter event loop in a dedicated background thread."""
        display = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        if not display:
            logger.warning("No DISPLAY or WAYLAND_DISPLAY environment variable detected. Running in headless mode.")
            return

        try:
            import tkinter as tk
        except ImportError:
            logger.warning("Tkinter is not installed. GUI visualization disabled.")
            return

        self.is_running = True
        self._thread = threading.Thread(target=self._run_gui_thread, daemon=True)
        self._thread.start()
        # Give GUI thread a moment to initialize
        time.sleep(0.15)

    def _run_gui_thread(self):
        import tkinter as tk

        try:
            self.root = tk.Tk()
            robot_type = getattr(self.robot, "robot_type", "generic").upper()
            self.root.title(f"Intelligent Speaker HRI - Mock Robot [{robot_type}]")
            self.root.geometry("520x460")
            self.root.resizable(False, False)
            self.root.configure(bg="#1e1e2e")

            # Header info bar
            self.header_label = tk.Label(
                self.root,
                text="🤖 Initializing Robot Telemetry...",
                font=("Consolas", 10, "bold"),
                fg="#a6adc8",
                bg="#181825",
                padx=10,
                pady=6
            )
            self.header_label.pack(fill=tk.X, side=tk.TOP)

            # Main visualization Canvas
            self.canvas = tk.Canvas(self.root, width=500, height=360, bg="#11111b", highlightthickness=0)
            self.canvas.pack(pady=8)

            # Bottom status label
            self.status_label = tk.Label(
                self.root,
                text="Status: Ready | Task Space Mode",
                font=("Consolas", 9),
                fg="#cdd6f4",
                bg="#1e1e2e"
            )
            self.status_label.pack(side=tk.BOTTOM, pady=4)

            # Register periodic redraw hook
            self._schedule_refresh()

            self.root.mainloop()
        except Exception as e:
            logger.error(f"Error in GUI window thread: {e}")
        finally:
            self.is_running = False

    def _schedule_refresh(self):
        if not self.is_running or not self.root:
            return
        try:
            self._draw_frame()
            self.root.after(50, self._schedule_refresh)  # 20 FPS redraw
        except Exception:
            pass

    def _draw_frame(self):
        if not self.canvas:
            return

        self.canvas.delete("all")
        state = self.robot.get_state()
        telemetry = self.robot.get_telemetry()
        robot_type = getattr(self.robot, "robot_type", "generic")
        is_estop = state.get("emergency_stop", False)

        # 1. Update Header Badges
        bat = telemetry.get("battery_percent", 0)
        curr = telemetry.get("motor_current_a", 0.0)
        fault = telemetry.get("fault_code", "0x00")
        bat_color = "#a6e3a1" if bat > 40 else "#fab387" if bat > 20 else "#f38ba8"
        estop_str = " | 🔴 [EMERGENCY STOPPED]" if is_estop else " | 🟢 [ACTIVE]"

        self.header_label.config(
            text=f"Bat: {bat}%  Current: {curr:.2f}A  Fault: {fault}{estop_str}",
            fg=bat_color
        )

        # 2. Render Based on Robot Type
        if robot_type == "arm":
            self._draw_arm(state)
        elif robot_type == "mobile":
            self._draw_mobile_robot(state)
        else:
            self._draw_generic_gauges(state)

    def _draw_arm(self, state):
        """Draws a 2-link planar manipulator arm with shoulder, elbow joints, and base yaw dial."""
        import tkinter as tk
        c = self.canvas
        ox, oy = 250, 310

        # Draw ground platform
        c.create_rectangle(50, 310, 450, 340, fill="#313244", outline="")
        c.create_rectangle(210, 290, 290, 310, fill="#45475a", outline="#89b4fa", width=2)

        # Joint angles from PWM channels (Ch0: Base, Ch1: Shoulder, Ch2: Elbow, Ch3: Gripper)
        pwms = state.get("pwm_channels", {})
        base_deg = pwms.get(0, 90.0)
        sh_deg = pwms.get(1, 45.0)
        el_deg = pwms.get(2, 60.0)
        grip = pwms.get(3, 90.0)

        # Base Yaw rotation dial (semi-circular compass on base)
        c.create_arc(ox - 30, oy - 20, ox + 30, oy + 40, start=0, extent=180, fill="#181825", outline="#fab387")
        base_rad = math.radians(180.0 - base_deg)
        bx = ox + 22 * math.cos(base_rad)
        by = (oy + 10) - 16 * math.sin(base_rad)
        c.create_line(ox, oy + 10, bx, by, fill="#fab387", width=3, arrow=tk.LAST)
        c.create_text(ox, oy + 26, text=f"Base: {base_deg:.0f}°", font=("Consolas", 8, "bold"), fill="#fab387")

        # Scale link lengths for screen (1 cm = 8 pixels)
        scale = 8.0
        l1 = getattr(self.robot, "link1", 15.0) * scale
        l2 = getattr(self.robot, "link2", 12.0) * scale

        # Forward Kinematics for drawing screen positions
        th1_rad = math.radians(180.0 - sh_deg)
        j1_x = ox + l1 * math.cos(th1_rad)
        j1_y = oy - l1 * math.sin(th1_rad)

        th2_rad = th1_rad - math.radians(el_deg)
        ee_x = j1_x + l2 * math.cos(th2_rad)
        ee_y = j1_y - l2 * math.sin(th2_rad)

        # Record end-effector path trail
        self.path_trail.append((ee_x, ee_y))
        if len(self.path_trail) > 60:
            self.path_trail.pop(0)

        # Draw trajectory trail
        if len(self.path_trail) > 1:
            for i in range(len(self.path_trail) - 1):
                c.create_line(
                    self.path_trail[i][0], self.path_trail[i][1],
                    self.path_trail[i+1][0], self.path_trail[i+1][1],
                    fill="#f5c2e7", width=2, dash=(2, 2)
                )

        # Link 1 (Shoulder to Elbow)
        c.create_line(ox, oy, j1_x, j1_y, fill="#89b4fa", width=8, capstyle="round")
        # Link 2 (Elbow to End-Effector)
        c.create_line(j1_x, j1_y, ee_x, ee_y, fill="#a6e3a1", width=6, capstyle="round")

        # Joint pivots
        c.create_oval(ox - 7, oy - 7, ox + 7, oy + 7, fill="#cba6f7", outline="#ffffff", width=2)
        c.create_oval(j1_x - 6, j1_y - 6, j1_x + 6, j1_y + 6, fill="#f9e2af", outline="#ffffff", width=2)

        # End-effector gripper
        c.create_oval(ee_x - 8, ee_y - 8, ee_x + 8, ee_y + 8, fill="#f38ba8", outline="#ffffff", width=2)

        # Annotation overlays
        pose = state.get("pose", {})
        cx_val = pose.get("x", 0.0)
        cy_val = pose.get("y", 0.0)
        c.create_text(50, 30, text=f"End-Effector (IK):\nX: {cx_val:5.1f} cm\nY: {cy_val:5.1f} cm", font=("Consolas", 10, "bold"), fill="#89dceb", anchor="nw")
        c.create_text(350, 30, text=f"Joints:\nBase:     {base_deg:5.1f}°\nShoulder: {sh_deg:5.1f}°\nElbow:    {el_deg:5.1f}°", font=("Consolas", 10, "bold"), fill="#f9e2af", anchor="nw")

    def _draw_mobile_robot(self, state):
        """Draws top-down arena view of 2-wheel differential drive |--| chassis."""
        c = self.canvas
        ox, oy = 250, 180

        # Draw grid
        for i in range(50, 460, 50):
            c.create_line(i, 20, i, 340, fill="#181825", dash=(2, 4))
        for j in range(20, 350, 50):
            c.create_line(50, j, 450, j, fill="#181825", dash=(2, 4))

        pose = state.get("pose", {})
        x_cm = pose.get("x", 0.0)
        y_cm = pose.get("y", 0.0)
        th_deg = pose.get("theta_deg", 0.0)

        # Scale: 1 cm = 1.0 pixel (arena bounds: +/- 150 cm)
        rx = ox + x_cm
        ry = oy - y_cm
        rad = math.radians(th_deg)

        # Chassis geometry: |--|
        # Two parallel drive wheels along heading orthogonal axis
        track_w = 40  # pixels width between parallel wheels
        wheel_l = 28  # wheel length
        wheel_w = 7   # wheel thickness

        # Direction vector (forward)
        dx = math.cos(rad)
        dy = -math.sin(rad)
        # Normal vector (lateral to wheels)
        nx = -dy
        ny = dx

        # Left wheel center & Right wheel center
        lw_x = rx - (track_w / 2) * nx
        lw_y = ry - (track_w / 2) * ny
        rw_x = rx + (track_w / 2) * nx
        rw_y = ry + (track_w / 2) * ny

        # Draw central chassis body connecting parallel wheels (-- of |--|)
        c.create_line(lw_x, lw_y, rw_x, rw_y, fill="#89b4fa", width=6)
        # Main chassis box
        c.create_oval(rx - 14, ry - 14, rx + 14, ry + 14, fill="#313244", outline="#89b4fa", width=2)

        # Draw Left Parallel Wheel (|)
        c.create_line(
            lw_x - (wheel_l / 2) * dx, lw_y - (wheel_l / 2) * dy,
            lw_x + (wheel_l / 2) * dx, lw_y + (wheel_l / 2) * dy,
            fill="#a6e3a1", width=wheel_w, capstyle="round"
        )
        # Draw Right Parallel Wheel (|)
        c.create_line(
            rw_x - (wheel_l / 2) * dx, rw_y - (wheel_l / 2) * dy,
            rw_x + (wheel_l / 2) * dx, rw_y + (wheel_l / 2) * dy,
            fill="#a6e3a1", width=wheel_w, capstyle="round"
        )

        # Front caster ball (forward balance point)
        caster_dist = 22
        caster_x = rx + caster_dist * dx
        caster_y = ry + caster_dist * dy
        c.create_line(rx, ry, caster_x, caster_y, fill="#585b70", width=3)
        c.create_oval(caster_x - 4, caster_y - 4, caster_x + 4, caster_y + 4, fill="#f9e2af", outline="")

        # Forward heading direction arrow
        c.create_line(rx, ry, rx + 35 * dx, ry + 35 * dy, fill="#f38ba8", width=3, arrow=tk.LAST)

        # Data annotations
        c.create_text(70, 35, text=f"Pose (Differential Drive):\nX:     {x_cm:6.1f} cm\nY:     {y_cm:6.1f} cm\nHeading θ: {th_deg:5.1f}°", font=("Consolas", 10, "bold"), fill="#cdd6f4", anchor="nw")
        pwms = state.get("pwm_channels", {})
        c.create_text(340, 35, text=f"Parallel Wheels:\nLeft:  {pwms.get(0, 0.0):5.1f}%\nRight: {pwms.get(1, 0.0):5.1f}%", font=("Consolas", 10, "bold"), fill="#a6e3a1", anchor="nw")

    def _draw_generic_gauges(self, state):
        """Fallback gauge rendering for generic multi-channel robots."""
        c = self.canvas
        pwms = state.get("pwm_channels", {})
        c.create_text(250, 40, text="GENERIC MULTI-CHANNEL ROBOT INTERFACE", font=("Consolas", 11, "bold"), fill="#89b4fa")

        y_offset = 80
        for ch, val in sorted(pwms.items()):
            c.create_text(80, y_offset, text=f"Channel {ch}:", font=("Consolas", 10, "bold"), fill="#cdd6f4", anchor="w")
            c.create_rectangle(180, y_offset - 8, 380, y_offset + 8, fill="#313244", outline="")
            pct = max(0.0, min(1.0, val / 180.0))
            fill_w = int(pct * 200)
            c.create_rectangle(180, y_offset - 8, 180 + fill_w, y_offset + 8, fill="#a6e3a1", outline="")
            c.create_text(410, y_offset, text=f"{val:5.1f}°", font=("Consolas", 10), fill="#fab387", anchor="w")
            y_offset += 35
