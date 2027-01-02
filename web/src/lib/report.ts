// The report is markdown stored in S3 next to its files (chart.png). The browser
// can't read S3 directly, so the API returns a short-lived link per file, and the
// report's relative references are swapped for them.

export function resolveFiles(markdown: string, files: Record<string, string>): string {
  return markdown.replace(/(!?\[[^\]]*\]\()([^)\s]+)(\))/g, (whole, open: string, target: string, close: string) => {
    const name = target.replace(/^\.\//, "");
    return files[name] ? `${open}${files[name]}${close}` : whole;
  });
}

// The first section ("## Answer" or the first paragraph) is shown separately on the
// page; the rest is the report body.
export function splitTitle(markdown: string): { title: string | null; body: string } {
  const m = markdown.match(/^#\s+(.+)\n/);
  return m ? { title: m[1].trim(), body: markdown.slice(m[0].length) } : { title: null, body: markdown };
}

// Drop a leading "**Answer:** ..." paragraph (the page shows the answer on its own).
export function dropAnswer(body: string): string {
  return body.replace(/^\s*\*\*Answer:\*\*[^\n]*(\n|$)/, "").replace(/^\s+/, "");
}

export function download(filename: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
