// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { projectForFolder, relevantProject, reportContext, reportFolder, routeProject, shortDevice } from "../src/lib/report.ts";

const P = (key: string, rel: string, path = `/home/you/Insync/x/Google Drive/life/${rel}`) => ({ key, name: key, path, rel });
const projects = [P("magic-todo", "personal/magic-todo"), P("devtools", "devtools"), P("keep", "devtools/keep"), P("keep2", "devtools/keep-2")];
const L = "/home/you/Insync/x/Google Drive/life/";

test("longest path prefix, on segment boundaries", () => {
  assert.equal(projectForFolder(projects, L + "devtools/keep/src")?.key, "keep");
  assert.equal(projectForFolder(projects, L + "devtools/keep")?.key, "keep");
  assert.equal(projectForFolder(projects, L + "devtools/keepsake")?.key, "devtools");
  assert.equal(projectForFolder(projects, L + "devtools/keep-2/")?.key, "keep2");
  assert.equal(projectForFolder(projects, "/elsewhere"), null);
  assert.equal(projectForFolder(projects, null), null);
});

test("a share path is its main project", () => {
  assert.equal(projectForFolder(projects, "/home/you/.local/share/magic-todo/shares/personal-magic-todo/yhtg/web2")?.key, "magic-todo");
  assert.equal(projectForFolder(projects, "/home/you/.local/share/magic-todo/shares/devtools-keep/ab12")?.key, "keep");
  assert.equal(projectForFolder(projects, "/home/you/.local/share/magic-todo/shares/nope/ab12"), null);
});

test("relevant project: named, then folder, then magic-todo", () => {
  assert.equal(relevantProject(projects, { project: "devtools", folder: L + "devtools/keep" })?.key, "devtools");
  assert.equal(relevantProject(projects, { folder: L + "devtools/keep/x" })?.key, "keep");
  assert.equal(relevantProject(projects, { project: "gone", folder: "/elsewhere" })?.key, "magic-todo");
  assert.equal(relevantProject(projects, {})?.key, "magic-todo");
  assert.equal(relevantProject([P("a", "a/a")], {}), null);
  assert.equal(relevantProject([P("mt", "personal/magic-todo")], {})?.key, "mt");
});

test("route project and ticket", () => {
  assert.deepEqual(routeProject(new URLSearchParams("pt=keep:ab-12")), { project: "keep", ticket: "ab-12" });
  assert.deepEqual(routeProject(new URLSearchParams("q=project:devtools+x")), { project: "devtools", ticket: null });
  assert.deepEqual(routeProject(new URLSearchParams("")), { project: null, ticket: null });
  // a job's frame (?pt=job:<name>, MTD-7i2hc4) is not a ticket of a project called "job"
  assert.deepEqual(routeProject(new URLSearchParams("pt=job:zz-sweep")), { project: null, ticket: null });
});

test("context", () => {
  const ua = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36";
  assert.equal(shortDevice(ua), "Pixel 8, Chrome 130");
  const c = reportContext({ screen: "today", url: "http://x/#/today", ua, build: "abc" });
  assert.deepEqual(c, { page: "Today", url: "http://x/#/today", device: "Pixel 8, Chrome 130", via: "to-do app", build: "abc" });
  const t = reportContext({ screen: "all", url: "u", ua, task: { id: "yhtg", title: "Bugs", cwd: "/f" } });
  assert.equal(t.page, "Task yhtg: Bugs"); assert.equal(t.task, "yhtg Bugs"); assert.equal(t.folder, "/f");
  const k = reportContext({ screen: "claude", url: "u", ua, ticket: "MTD-1", project: "magic-todo" });
  assert.equal(k.page, "Pebble: magic-todo ticket MTD-1"); assert.equal(k.ticket, "MTD-1");
});

test("a run's folder wins over the task's assigned one (MTD-dpj2xj)", () => {
  const share = "/home/you/.local/share/magic-todo/shares/devtools-keep/ab12";
  assert.equal(reportFolder({ assignee_cwd: null }, { cwd: share }), share);
  assert.equal(reportFolder({ assignee_cwd: L + "devtools" }, { cwd: share }), share);
  assert.equal(reportFolder({ assignee_cwd: L + "devtools" }, { cwd: "" }), L + "devtools");
  assert.equal(reportFolder({ assignee_cwd: L + "devtools" }, null), L + "devtools");
  assert.equal(reportFolder(null, null), null);
  assert.equal(relevantProject(projects, { folder: reportFolder({ assignee_cwd: null }, { cwd: share }) })?.key, "keep");
});
