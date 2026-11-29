// A queued Claude job the server says waits for the watch or phone on adb (dispatch.wait_reasons:
// "Waiting for the watch on wireless debugging (adb)"). The pill then says what it needs.
export function deviceWait(reason?: string | null): string | null {
  const m = reason?.match(/^Waiting for the (phone and watch|phone|watch)\b/);
  return m ? `Needs ${m[1].replace(" and ", " + ")}` : null;
}
