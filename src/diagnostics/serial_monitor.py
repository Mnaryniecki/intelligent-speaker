"""
Physical Serial Diagnostic Monitor for ESP32-C3 SuperMini Co-Processor.
Reads real-time FreeRTOS diagnostic and telemetry frames over UART / USB-CDC at 115200 baud.
"""

import time
import re
import logging
from typing import Dict, Any, List, Optional
from .base import BaseDiagnosticMonitor

logger = logging.getLogger("SerialDiagnosticMonitor")


class SerialDiagnosticMonitor(BaseDiagnosticMonitor):
    """Physical serial interface connecting Raspberry Pi 5 to ESP32-C3 SuperMini."""

    def __init__(self, port: str = "/dev/ttyUSB0", baudrate: int = 115200, timeout: float = 0.5):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.serial_conn = None
        self._log_history: List[str] = []
        self._latest_telemetry: Dict[str, Any] = {
            "battery_voltage": 0.0,
            "battery_percent": 0,
            "motor_current_a": 0.0,
            "mcu_temp_c": 0.0,
            "fault_code": "0x00",
            "status": "DISCONNECTED",
            "timestamp": time.time()
        }

        self._connect()

    def _connect(self):
        try:
            import serial
            self.serial_conn = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
            logger.info(f"Connected to ESP32-C3 on {self.port} @ {self.baudrate} baud")
        except (ImportError, Exception) as e:
            logger.warning(
                f"Could not open physical serial port {self.port}: {e}. "
                "Ensure ESP32-C3 is plugged in or use MockSerialMonitor."
            )
            self.serial_conn = None

    def _parse_line(self, line: str):
        """Parses lines like: [TELEMETRY] Bat=8.12V (80%) | I=0.42A | Temp=38.5C | Fault=0x00"""
        self._log_history.append(line)
        if len(self._log_history) > 50:
            self._log_history.pop(0)

        # Regex match telemetry fields
        v_match = re.search(r"Bat=([0-9.]+)V", line)
        pct_match = re.search(r"\((\d+)%\)", line)
        i_match = re.search(r"I=([0-9.]+)A", line)
        temp_match = re.search(r"Temp=([0-9.]+)C", line)
        fault_match = re.search(r"Fault=(0x[0-9A-Fa-f]+)", line)

        if v_match:
            self._latest_telemetry["battery_voltage"] = float(v_match.group(1))
        if pct_match:
            self._latest_telemetry["battery_percent"] = int(pct_match.group(1))
        if i_match:
            self._latest_telemetry["motor_current_a"] = float(i_match.group(1))
        if temp_match:
            self._latest_telemetry["mcu_temp_c"] = float(temp_match.group(1))
        if fault_match:
            code = fault_match.group(1)
            self._latest_telemetry["fault_code"] = code
            self._latest_telemetry["status"] = "NOMINAL" if code in ("0x00", "0x0") else "FAULT"

        self._latest_telemetry["timestamp"] = time.time()

    def read_telemetry(self) -> Dict[str, Any]:
        if self.serial_conn and self.serial_conn.is_open:
            try:
                # Read all pending lines
                while self.serial_conn.in_waiting > 0:
                    raw_line = self.serial_conn.readline().decode("utf-8", errors="ignore").strip()
                    if raw_line:
                        self._parse_line(raw_line)
            except Exception as e:
                logger.error(f"Error reading serial line: {e}")

        return dict(self._latest_telemetry)

    def get_recent_logs(self, max_lines: int = 10, lines: Optional[int] = None) -> List[str]:
        limit = lines if lines is not None else max_lines
        return self._log_history[-limit:]

    def get_health_summary(self) -> str:
        telemetry = self.read_telemetry()
        if telemetry["status"] == "DISCONNECTED":
            return "Physical ESP32 serial co-processor is currently disconnected."
        elif telemetry["status"] == "NOMINAL":
            return (
                f"Robot battery is at {telemetry['battery_percent']} percent, "
                f"motor current is {telemetry['motor_current_a']} amps, "
                f"and all systems are operating nominally."
            )
        else:
            return (
                f"Hardware fault detected with code {telemetry['fault_code']}. "
                f"Battery is at {telemetry['battery_percent']} percent."
            )
