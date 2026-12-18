import argparse
from getpass import getpass

import uvicorn

from mapper.pipeline import map_atoms, prepare_manual, report_from_mapping_files


def main():
    parser = argparse.ArgumentParser(description="Prepare atom-mapped XYZ pairs")
    commands = parser.add_subparsers(dest="command")
    for command in ("map", "prepare", "import"):
        cli = commands.add_parser(command)
        cli.add_argument("reactant")
        cli.add_argument("product")
        cli.add_argument("--out", required=True)
        if command == "import":
            cli.add_argument("mapping")
    args = parser.parse_args()
    if args.command == "map":
        map_atoms(args.reactant, args.product, out_dir=args.out, api_key=getpass("Polza API key: "))
    elif args.command == "prepare":
        prepare_manual(args.reactant, args.product, out_dir=args.out)
    elif args.command == "import":
        report_from_mapping_files(args.reactant, args.product, args.mapping,
                                  source_format="already_mapped", out_dir=args.out)
    else:
        uvicorn.run("mapper.api:app", host="0.0.0.0", port=8000, reload=False)


if __name__ == "__main__":
    main()
