/*
 * Tag links: "Write NFC tag" (Chrome on Android, which has Web NFC) and "Copy link".
 * The button is only shown where the browser can write tags; it needs HTTPS.
 */
var canWrite = typeof window !== "undefined" && "NDEFReader" in window;
var WRITE_TIMEOUT_MS = 30000;

export function writeErrorText(err) {
  var name = err && err.name;
  if (name === "AbortError") return "No tag was found in 30 seconds. Press Write NFC tag and try again.";
  if (name === "NotAllowedError") return "NFC is turned off or not allowed. Turn on NFC, and allow it for this site in Chrome.";
  if (name === "NotSupportedError") return "This phone can't write NFC tags.";
  if (name === "NetworkError") return "The tag moved away before it was written. Hold it still and try again.";
  return "Couldn't write the tag" + (err && err.message ? ": " + err.message : ".");
}

function setup(box) {
  var url = box.getAttribute("data-url");
  var write = box.querySelector(".nfc-write");
  var copy = box.querySelector(".nfc-copy");
  var out = box.querySelector(".nfc-status");
  function say(text) { if (out) out.textContent = text; }

  if (canWrite && write) {
    write.hidden = false;
    write.addEventListener("click", async function () {
      write.disabled = true;
      say("Hold the tag against the back of your phone…");
      var abort = new AbortController();
      var timer = setTimeout(function () { abort.abort(); }, WRITE_TIMEOUT_MS);
      try {
        await new window.NDEFReader().write({ records: [{ recordType: "url", data: url }] }, { signal: abort.signal });
        say("Written. Tap the tag to check it opens this page.");
      } catch (err) {
        say(writeErrorText(err));
      } finally {
        clearTimeout(timer);
        write.disabled = false;
      }
    });
  }
  if (copy) {
    copy.addEventListener("click", function () {
      var done = function () { say("Link copied."); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(done, function () { window.prompt("Copy this link:", url); });
      } else {
        window.prompt("Copy this link:", url);
      }
    });
  }
}

if (typeof document !== "undefined") document.querySelectorAll(".nfc").forEach(setup);
