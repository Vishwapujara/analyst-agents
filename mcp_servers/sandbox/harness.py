"""Runs INSIDE the sandbox process: sets up the tables, runs the analysis code,
and writes what happened to result.json in the working folder.

The runner copies this file into the working folder, so the sandbox never
needs to read the project's source code.

Inside the analysis code these names are available:
    pd, np          pandas and numpy
    load_table(n)   one of the Parquet tables as a DataFrame
    TABLES          the table names
and a variable named `result`, if the code sets one, is returned as data.
"""

import json
import os
import sys
import traceback

MAX_RESULT_ROWS = 1000


def describe(value) -> dict:
    """Turn the code's `result` into JSON-friendly data."""
    import numpy as np
    import pandas as pd

    if isinstance(value, pd.Series):
        value = value.to_frame()
    if isinstance(value, pd.DataFrame):
        shown = value.head(MAX_RESULT_ROWS).reset_index()
        split = json.loads(shown.to_json(orient="split", date_format="iso", default_handler=str))
        # to_json writes inf as null, so a division by zero would look like a blank
        # cell: say so explicitly (2.5)
        numbers = value.select_dtypes("number").to_numpy(dtype=float)
        return {"type": "dataframe", "shape": list(value.shape),
                "columns": [str(c) for c in split["columns"]], "rows": split["data"],
                "truncated": len(value) > MAX_RESULT_ROWS,
                "infinite": bool(numbers.size and np.isinf(numbers).any())}
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, (int, float, str, bool)) or value is None:
        return {"type": "scalar", "value": value}
    try:
        return {"type": "json", "value": json.loads(json.dumps(value, default=str))}
    except (TypeError, ValueError):
        return {"type": "other", "repr": repr(value)[:2000]}


def analysis_line(tb) -> int | None:
    """The line number in the analysis code where the error happened."""
    line = None
    for frame in traceback.extract_tb(tb):
        if frame.filename == "<analysis>":
            line = frame.lineno
    return line


def main() -> None:
    workdir, data_dir = sys.argv[1], sys.argv[2]
    os.chdir(workdir)
    out: dict = {"status": "ok"}
    code = open("code.py").read()
    try:
        import numpy as np
        import pandas as pd

        # No data folder (e.g. CI, where data is never committed): the sandbox
        # still runs code; load_table says no tables exist (found in 2.4)
        files = os.listdir(data_dir) if os.path.isdir(data_dir) else []
        tables = sorted(f[:-8] for f in files
                        if f.endswith(".parquet") and not f.startswith("online_retail_raw"))

        def load_table(name: str):
            if name not in tables:
                hint = "" if tables else " (no data built: run `uv run python -m data.build`)"
                raise ValueError(f"unknown table {name!r}; available tables: {tables}{hint}")
            df = pd.read_parquet(os.path.join(data_dir, f"{name}.parquet"))
            # The files store text as 'category' to save space. Analysis code
            # expects plain text (fillna, merge, groupby behave as usual), so
            # hand it plain strings: ~150 MB more for the biggest table.
            for col in df.select_dtypes("category").columns:
                df[col] = df[col].astype("str")
            return df

        namespace = {"pd": pd, "np": np, "load_table": load_table, "TABLES": tables,
                     "__name__": "__analysis__"}
        exec(compile(code, "<analysis>", "exec"), namespace)
        if "result" in namespace:
            out["result"] = describe(namespace["result"])
    except SyntaxError as e:
        out = {"status": "error", "error_type": "SyntaxError", "message": e.msg,
               "line": e.lineno, "traceback": "".join(traceback.format_exception_only(e))}
    except SystemExit as e:
        out = {"status": "error", "error_type": "SystemExit",
               "message": f"the code called exit({e.code}); don't exit, just finish", "line": None,
               "traceback": ""}
    except BaseException as e:  # noqa: BLE001 - every failure must be reported, not crash
        out = {"status": "error", "error_type": type(e).__name__, "message": str(e)[:2000],
               "line": analysis_line(e.__traceback__),
               "traceback": "".join(traceback.format_exception(e))}
    if out.get("line"):
        lines = code.splitlines()
        if 0 < out["line"] <= len(lines):
            out["source_line"] = lines[out["line"] - 1].strip()
    sys.stdout.flush()
    with open("result.json", "w") as f:
        json.dump(out, f, default=str)


if __name__ == "__main__":
    main()
