import { describe, expect, it } from "vitest";
import { parseConfig } from "./config";
import { ago, model, seconds } from "./format";
import { dropAnswer, resolveFiles, splitTitle } from "./report";
import { progress, stepStates } from "./stages";

describe("config", () => {
  const good = {
    env: "dev", region: "us-east-1", apiBaseUrl: "https://x.example/v1/", userPoolId: "us-east-1_abc",
    clientId: "c", authDomain: "d.auth.us-east-1.amazoncognito.com",
  };
  it("accepts a complete config and trims the API's trailing slash", () => {
    expect(parseConfig(good).apiBaseUrl).toBe("https://x.example/v1");
  });
  it("names what is missing", () => {
    expect(() => parseConfig({ ...good, clientId: undefined })).toThrow("clientId");
    expect(() => parseConfig(null)).toThrow();
  });
});

describe("stages", () => {
  it("marks steps before the current one done", () => {
    expect(stepStates("running", "analyze")).toEqual(["done", "done", "done", "done", "active", "todo", "todo"]);
  });
  it("treats 'starting' and 'resume' as the steps they belong to", () => {
    expect(stepStates("running", "starting")[1]).toBe("active");
    expect(stepStates("running", "resume")[3]).toBe("active");
  });
  it("shows where a run failed", () => {
    expect(stepStates("failed", "review")[5]).toBe("failed");
  });
  it("is all done when the run is, and progress never passes 100", () => {
    expect(stepStates("done", "done").every((s) => s === "done")).toBe(true);
    expect(progress("done", "done")).toBe(100);
    expect(progress("queued", "queued")).toBeGreaterThan(0);
    expect(progress("running", "write")).toBeLessThan(100);
  });
});

describe("report", () => {
  it("swaps the report's file references for their links, and leaves others alone", () => {
    const md = "![Chart of the result](chart.png)\n![x](./chart.png)\n[src](https://example.com)";
    const out = resolveFiles(md, { "chart.png": "https://s3/signed?x=1" });
    expect(out).toBe("![Chart of the result](https://s3/signed?x=1)\n![x](https://s3/signed?x=1)\n[src](https://example.com)");
  });
  it("separates the title (the question) from the body", () => {
    expect(splitTitle("# How many?\n\n**Answer:** 5")).toEqual({ title: "How many?", body: "\n**Answer:** 5" });
    expect(splitTitle("no title").title).toBeNull();
  });
  it("drops the answer paragraph the page already shows, and nothing else", () => {
    expect(dropAnswer("\n**Answer:** 5 orders.\n\n## Result\n")).toBe("## Result\n");
    expect(dropAnswer("## Result\n**Answer:** in a table")).toBe("## Result\n**Answer:** in a table");
  });
});

describe("format", () => {
  it("formats durations", () => {
    expect(seconds(0.16)).toBe("160 ms");
    expect(seconds(3.24)).toBe("3.2 s");
    expect(seconds(44.6)).toBe("45 s");
    expect(seconds(125)).toBe("2 min 5 s");
    expect(seconds(null)).toBe("–");
  });
  it("says how long ago", () => {
    expect(ago(1000, 1010)).toBe("just now");
    expect(ago(1000, 1000 + 600)).toBe("10 min ago");
    expect(ago(1000, 1000 + 7200)).toBe("2 h ago");
  });
  it("shows a model without its provider prefix", () => {
    expect(model("groq/openai/gpt-oss-120b")).toBe("gpt-oss-120b (groq)");
  });
});
