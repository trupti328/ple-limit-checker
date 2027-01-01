"""Starts the Limit Checker on $PORT (see harness.py)."""
import harness
import taskbridge

if __name__ == "__main__":
  taskbridge.run(harness.solve)
