"""Run the whole data build: download -> convert -> 4 tables -> sales_lines.

Run: uv run python -m data.build
"""

from data import build_tables, convert, download, sales_lines


def main() -> None:
    download.main()
    convert.main()
    build_tables.main()
    sales_lines.main()


if __name__ == "__main__":
    main()
