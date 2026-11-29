// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { prepareMath } from "../src/lib/math.ts";

const text = (s: string) => prepareMath(s).text;
const math = (s: string) => prepareMath(s).math;

test("money stays money", () => {
  for (const s of ["$5 and $10", "costs $20-$30", "paid $5 (was $7)", "$1,000 or $2,000", "quote $35.", "$5,$6", "$"]) {
    assert.equal(math(s), false, s);
    assert.ok(!/(^|[^\\])\$/.test(text(s)), `every $ escaped in ${JSON.stringify(text(s))}`);
  }
  assert.equal(text("$5 and $10"), "\\$5 and \\$10");
});

test("inline maths is kept", () => {
  assert.equal(text("so $x^2$ grows"), "so $x^2$ grows");
  assert.equal(text("$\\alpha$, $\\{a\\}$ and $x$"), "$\\alpha$, $\\{a\\}$ and $x$");
  assert.equal(text("I have $5 left, so $n = 5$"), "I have \\$5 left, so $n = 5$");
  assert.equal(math("$x$"), true);
});

test("display maths: $$ blocks, one-line $$...$$ and \\[...\\]", () => {
  assert.equal(text("$$\na+b\n$$"), "\n$$\na+b\n$$\n");
  assert.equal(text("see\n$$ E = mc^2 $$\nok"), "see\n\n$$\nE = mc^2\n$$\n\nok");
  assert.equal(text("x $$a$$ y"), "x $$a$$ y");
  assert.equal(text("then \\[ \\frac{1}{2} \\] done"), "then \n$$\n\\frac{1}{2}\n$$\n done");
  assert.equal(text("$$a \\\\[2pt] b$$"), "\n$$\na \\\\[2pt] b\n$$\n");
});

test("\\(...\\) is inline maths", () => {
  assert.equal(text("where \\( x > 0 \\) holds"), "where $$x > 0$$ holds");
  assert.equal(math("\\(x\\)"), true);
});

test("code is left alone", () => {
  assert.equal(text("run `echo $HOME $PATH` now"), "run `echo $HOME $PATH` now");
  assert.equal(text("```sh\nexport A=$B\necho $A\n```\nthen $5"), "```sh\nexport A=$B\necho $A\n```\nthen \\$5");
  assert.equal(math("`$x$`"), false);
});

test("escaped dollars stay escaped", () => {
  assert.equal(text("\\$5 and \\$x\\$"), "\\$5 and \\$x\\$");
  assert.equal(math("\\$x\\$"), false);
});
