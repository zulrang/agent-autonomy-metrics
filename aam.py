"""Run agent-autonomy-metrics from a copied checkout: `python aam.py --config PATH <command>`."""
import sys

from agent_autonomy_metrics.cli import main

if __name__ == "__main__":
    sys.exit(main())
