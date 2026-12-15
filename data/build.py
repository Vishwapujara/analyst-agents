"""Run the whole data build: download -> convert -> 4 tables -> sales_lines + return_lines.

Run: uv run python -m data.build
"""

from data import build_tables, convert, download, views


def main() -> None:
    download.main()
    convert.main()
    build_tables.main()
    views.main()


if __name__ == "__main__":
    main()
