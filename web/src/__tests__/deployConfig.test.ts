import { describe, it, expect } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

const webRoot = path.resolve(__dirname, "..", "..");

describe("GitHub Pages deploy config", () => {
  const pkg = JSON.parse(readFileSync(path.join(webRoot, "package.json"), "utf8"));

  it("has the deploy script", () => {
    expect(pkg.scripts.deploy).toBe("gh-pages -d dist");
  });

  it("builds with tsc and vite only, with no clean script", () => {
    expect(pkg.scripts.build).toBe("tsc && vite build");
    expect(pkg.scripts).not.toHaveProperty("clean");
  });

  it("has gh-pages in devDependencies", () => {
    expect(pkg.devDependencies).toHaveProperty("gh-pages");
  });

  it("has web/README.md that mentions npm run deploy", () => {
    const readme = path.join(webRoot, "README.md");
    expect(existsSync(readme)).toBe(true);
    expect(readFileSync(readme, "utf8")).toContain("npm run deploy");
  });

  it("keeps one shell per README code block and deploys after every build", () => {
    const text = readFileSync(path.join(webRoot, "README.md"), "utf8");
    const blocks = [...text.matchAll(/```[^\n]*\n([\s\S]*?)```/g)].map((m) => m[1]);
    expect(blocks.length).toBeGreaterThan(0);
    for (const block of blocks) {
      expect(block.includes("BASE_PATH=/") && block.includes("$env:BASE_PATH")).toBe(false);
      if (block.includes("npm run build")) {
        expect(block).toContain("npm run deploy");
      }
    }
  });
});
