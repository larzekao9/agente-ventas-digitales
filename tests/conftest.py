"""Ajustes comunes de las pruebas."""

import os

# Las pruebas no esperan a que el cliente «termine de escribir».
os.environ.setdefault("MESSAGE_WAIT_SECONDS", "0")
# Ni las pruebas de integración avisan a la bandeja del ARM: escribirían en el ARM real.
os.environ.setdefault("ARM_AVISAR_BANDEJA", "0")
# Las pruebas heredadas ejercitan el cerebro anterior y sus piezas. El producto arranca siempre con
# el nuevo (ver test_digital_agent.py): aquí se elige el otro a propósito, no por defecto.
os.environ.setdefault("AGENT_MODE", "actual")
os.environ.setdefault("MODEL_PROVIDER", "ollama")
