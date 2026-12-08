// Fails the build unless the offline page keeps exactly one data placeholder and nothing external.
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../dist-offline/index.html", import.meta.url), "utf8");
const tag = '<script id="skillcheck-data" type="application/json">__SKILLCHECK_DATA__</script>';
const count = html.split("__SKILLCHECK_DATA__").length - 1;
const errors = [];
if (count !== 1) errors.push(`placeholder appears ${count} times, expected 1`);
if (!html.includes(tag)) errors.push("placeholder script tag was altered");
if (/<script[^>]+\bsrc=|<link[^>]+rel="stylesheet"/.test(html)) errors.push("page references external assets");
if (errors.length) {
  console.error(`dist-offline/index.html: ${errors.join("; ")}`);
  process.exit(1);
}
console.log(`dist-offline/index.html ok (${(html.length / 1024).toFixed(0)} KiB)`);
