// Lets node's test runner load app modules that use the "@/" alias and extensionless imports (selectors.ts and
// what it imports). Used as: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import { register } from "node:module";
import { fileURLToPath } from "node:url";

const src = fileURLToPath(new URL("../src/", import.meta.url));
const hooks = "data:text/javascript," + encodeURIComponent(`
import { existsSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
const src = ${JSON.stringify(src)};
export async function resolve(specifier, context, next) {
  let path = null;
  if (specifier.startsWith("@/")) path = src + specifier.slice(2);
  else if ((specifier.startsWith("./") || specifier.startsWith("../")) && context.parentURL) path = fileURLToPath(new URL(specifier, context.parentURL));
  if (path && !/\\.[a-z]+$/.test(path)) {
    for (const ext of [".ts", ".tsx", "/index.ts"]) if (existsSync(path + ext)) return next(pathToFileURL(path + ext).href, context);
  }
  if (path && specifier.startsWith("@/")) return next(pathToFileURL(path).href, context);
  return next(specifier, context);
}
`);
register(hooks);
