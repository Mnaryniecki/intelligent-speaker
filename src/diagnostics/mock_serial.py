"""
Headless Mock Serial Diagnostic Monitor.
Simulates ESP32-C3 FreeRTOS serial telemetry stream over UART/USB-CDC.
Produces realistic sensor data (ADC, motor current, battery, fault codes).
"""

import time
import random
from typing import Dict, Any, List, Optional
from .base import BaseDiagnosticMonitor


class MockSerialMonitor(BaseDiagnosticMonitor):
    """Simulates real-time telemetry from the RTOS worker co-processor."""

    def __init__(self, simulate_latency_ms: float = 15.0):
        self.simulate_latency_s = simulate_latency_ms / 1000.0
        self.simulated_fault_code: str = "0x00"
        self._log_history: List[str] = []
        self._generate_initial_logs()

    def _generate_initial_logs(self):
        timestamp = time.strftime("%H:%M:%S")
        self._log_history = [
            f"[{timestamp}] [ESP32-RTOS] TaskScheduler started (TickRate=1000Hz)",
            f"[{timestamp}] [ADC] 12-bit calibration loaded (Vref=1100mV)",
            f"[{timestamp}] [LEDC] Hardware PWM timer0 active on GPIO2, GPIO3",
            f"[{timestamp}] [STATUS] Battery: 8.12V | Current: 0.42A | Status: OK"
        ]

    def inject_fault(self, fault_code: str):
        """Simulate an error condition (e.g., 0x4B - OVERCURRENT_DETECTED)."""
        self.simulated_fault_code = fault_code
        timestamp = time.strftime("%H:%M:%S")
        self._log_history.append(f"[{timestamp}] [ALERT] Fault triggered: code={fault_code}")

    def clear_fault(self):
        """Clear error condition back to nominal (0x00)."""
        self.simulated_fault_code = "0x00"

    def read_telemetry(self) -> Dict[str, Any]:
        if self.simulate_latency_s > 0:
            time.sleep(self.simulate_latency_s)

        # Generate realistic fluctuating values
        voltage = round(random.uniform(7.8, 8.2), 2)
        current = round(random.uniform(0.35, 0.75), 2)
        cpu_temp = round(random.uniform(36.0, 42.5), 1)
        battery_pct = int(((voltage - 7.0) / 1.4) * 100)
        battery_pct = max(0, min(100, battery_pct))

        telemetry = {
            "battery_voltage": voltage,
            "battery_percent": battery_pct,
            "motor_current_a": current,
            "mcu_temp_c": cpu_temp,
            "fault_code": self.simulated_fault_code,
            "status": "NOMINAL" if self.simulated_fault_code == "0x00" else "FAULT",
            "timestamp": time.time()
        }

        # Append to log history
        timestamp_str = time.strftime("%H:%M:%S")
        self._log_history.append(
            f"[{timestamp_str}] [TELEMETRY] Bat={voltage}V ({battery_pct}%) | "
            f"I={current}A | Temp={cpu_temp}C | Fault={self.simulated_fault_code}"
        )
        if len(self._log_history) > 50:
            self._log_history.pop(0)

        return telemetry

    def get_recent_logs(self, max_lines: int = 10, lines: Optional[int] = None) -> List[str]:
        limit = lines if lines is not None else max_lines
        return self._log_history[-limit:]

    def get_health_summary(self) -> str:
        telemetry = self.read_telemetry()
        if telemetry["status"] == "NOMINAL":
            return (
                f"Robot battery is at {telemetry['battery_percent']} percent, "
                f"motor current is {telemetry['motor_current_a']} amps, "
                f"and all systems are operating nominally."
            )
        else:
            return (
                f"Warning: Hardware fault detected with code {telemetry['fault_code']}. "
                f"Battery is at {telemetry['battery_percent']} percent, "
                f"current draw is {telemetry['motor_current_a']} amps."
            )
