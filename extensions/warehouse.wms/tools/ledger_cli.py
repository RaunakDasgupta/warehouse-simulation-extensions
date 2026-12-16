"""Operator commands on the warehouse ledger, outside Isaac (WS.5: these replaced the shop's old /simulation calls). Run with any Python that
has psycopg 3, such as the storefront backend's venv, with WAREHOUSE_LEDGER_URL set as for Isaac:

    python -B ledger_cli.py trolley ORD_1007 ORD_1008      ask for a trolley run with these orders (all or none)
    python -B ledger_cli.py replenish 2                     two replenishment pallets for the forklifts
    python -B ledger_cli.py put-down PACKING_IN CARTON_1001 a load that was on a vehicle when the run stopped is at this port now
    python -B ledger_cli.py check                           the ledger's cross-checks; prints ok or the issues
"""
import argparse
import json
import os
import sys
import types
from pathlib import Path

# the ledger module without the package start (which imports Kit modules)
package = types.ModuleType("warehouse_wms")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "warehouse_wms")]
sys.modules["warehouse_wms"] = package
from warehouse_wms.ledger import Ledger  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("trolley").add_argument("orders", nargs="+")
    commands.add_parser("replenish").add_argument("count", type=int)
    put = commands.add_parser("put-down")
    put.add_argument("port")
    put.add_argument("load")
    commands.add_parser("check")
    args = parser.parse_args(argv)
    url = os.environ.get("WAREHOUSE_LEDGER_URL", "").strip()
    if not url:
        parser.error("set WAREHOUSE_LEDGER_URL to the store's database (DATABASE_URL in storefront/backend/.env), as for Isaac")
    ledger = Ledger(url)
    try:
        if args.command == "trolley":
            result = ledger.request_trolley(args.orders)
        elif args.command == "replenish":
            result = ledger.seed_demo(0, 0, args.count)
        elif args.command == "put-down":
            ledger.mark_unknown(args.port, "put down by the operator after a stop")
            result = ledger.reconcile_slot(args.port, "occupied", args.load)
        else:
            result = ledger.reconciliation()
        print(json.dumps(result, indent=1, default=str))
        return 0 if args.command != "check" or result["ok"] else 1
    finally:
        ledger.close()


if __name__ == "__main__":
    sys.exit(main())
