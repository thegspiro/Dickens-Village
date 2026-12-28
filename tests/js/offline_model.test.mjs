// Run with: node --test tests/js/offline_model.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import * as m from "../../app/static/offline/model.mjs";

const F = ["name", "storage_tub", "condition_grade", "notes"];
const serverRow = (over) => ({ id: 7, version: 1, client_uuid: null, name: "Mill", storage_tub: "1",
  condition_grade: "good", notes: null, ...over });

function synced() {
  return m.mergeSnapshot([], [serverRow()], F, "", null).put[0];
}

test("snapshot creates records keyed by server id", () => {
  const rec = synced();
  assert.equal(rec.key, "s-7");
  assert.deepEqual(rec.local, { name: "Mill", storage_tub: "1", condition_grade: "good", notes: null });
  assert.equal(m.isPending(rec), false);
});

test("editing records the starting value once and only for changed fields", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2", name: "Mill" }, F);
  rec = m.editRecord(rec, { storage_tub: "3" }, F);
  assert.deepEqual(rec.dirty, { storage_tub: "1" });
  assert.deepEqual(m.patchPayload(rec), { base: { storage_tub: "1" }, changes: { storage_tub: "3" } });
  assert.equal(m.isPending(rec), true);
});

test("a newer snapshot updates untouched fields but keeps unsent edits and their base", () => {
  const rec = m.editRecord(synced(), { storage_tub: "2" }, F);
  const { put } = m.mergeSnapshot([rec], [serverRow({ version: 2, condition_grade: "fair", storage_tub: "5" })],
    F, "", null);
  assert.equal(put[0].local.condition_grade, "fair");
  assert.equal(put[0].local.storage_tub, "2");
  assert.deepEqual(put[0].dirty, { storage_tub: "1" }); // still the value the edit started from
});

test("afterPatch clears only fields not edited again in the meantime", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2", notes: "chip" }, F);
  const sent = m.patchPayload(rec).changes;
  rec = m.editRecord(rec, { notes: "two chips" }, F);
  rec = m.afterPatch(rec, sent, serverRow({ version: 2, storage_tub: "2", notes: "chip" }), F);
  assert.deepEqual(rec.dirty, { notes: null });
  assert.equal(rec.local.notes, "two chips");
  assert.equal(rec.server.version, 2);
});

test("conflict resolution: theirs drops the edit, mine rebases it", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2", notes: "x" }, F);
  rec = m.afterConflict(rec, [
    { field: "storage_tub", base: "1", mine: "2", theirs: "3" },
    { field: "notes", base: null, mine: "x", theirs: "y" },
  ], serverRow({ version: 2, storage_tub: "3", notes: "y" }), F);
  assert.equal(m.needsAttention(rec), true);
  rec = m.resolveConflict(rec, { storage_tub: "theirs", notes: "mine" });
  assert.equal(rec.local.storage_tub, "3");
  assert.equal(rec.local.notes, "x");
  assert.deepEqual(rec.dirty, { notes: "y" });
  assert.equal(rec.conflict, null);
});

test("new records are created, then follow the server", () => {
  let rec = m.newLocalRecord("", "11111111-1111-4111-8111-111111111111", { name: "Carolers", storage_tub: "2" }, F);
  assert.equal(rec.key, "c-11111111-1111-4111-8111-111111111111");
  assert.equal(m.isPending(rec), true);
  const sent = { ...rec.local };
  rec = m.editRecord(rec, { notes: "added while uploading" }, F);
  rec = m.afterCreate(rec, sent, serverRow({ id: 9, name: "Carolers", storage_tub: "2", condition_grade: null,
    client_uuid: rec.client_uuid }), F);
  assert.equal(rec.id, 9);
  assert.equal(rec.key, "c-11111111-1111-4111-8111-111111111111"); // key stays stable for the UI
  assert.deepEqual(rec.dirty, { notes: null });
  assert.equal(rec.local.notes, "added while uploading");
});

test("snapshot matches a created record by client_uuid when the create reply was lost", () => {
  const uuid = "22222222-2222-4222-8222-222222222222";
  const rec = m.newLocalRecord("", uuid, { name: "Carolers" }, F);
  const { put, remove } = m.mergeSnapshot([rec], [serverRow({ id: 10, name: "Carolers", client_uuid: uuid })],
    F, "", null);
  assert.equal(put.length, 1);
  assert.equal(put[0].key, rec.key);
  assert.equal(put[0].id, 10);
  assert.equal(m.isPending(put[0]), false);
  assert.deepEqual(remove, []);
});

test("records deleted on the server are removed, or flagged if they have unsent edits", () => {
  const clean = synced();
  const edited = { ...m.editRecord(synced(), { notes: "x" }, F), key: "s-8", id: 8 };
  const unsent = m.newLocalRecord("", "33333333-3333-4333-8333-333333333333", { name: "New" }, F);
  const { put, remove } = m.mergeSnapshot([clean, edited, unsent], [], F, "", null);
  assert.deepEqual(remove, ["s-7"]);
  assert.equal(put.length, 1);
  assert.match(put[0].error.message, /deleted on another device/);
});

test("catalog search ranks item numbers first and accepts digits only", () => {
  const entries = [
    { id: 1, item_number: "56.65005", name: "Christmas Carol Cottage" },
    { id: 2, item_number: "56.65005", name: "Fezziwig's Warehouse", parent_name: "Christmas Carol Cottage" },
    { id: 3, item_number: "56.58539", name: "The Big Prize Turkey" },
    { id: 4, item_number: "6015650", name: "Lord Lilliput's Cottage" },
  ];
  assert.deepEqual(m.searchCatalog(entries, "65005").map((e) => e.id), [1, 2]);
  assert.deepEqual(m.searchCatalog(entries, "5665005").map((e) => e.id), [1, 2]);
  assert.deepEqual(m.searchCatalog(entries, "cottage").map((e) => e.id), [1, 4]);
  assert.deepEqual(m.searchCatalog(entries, "x"), []);
});

test("catalogFill mirrors the website lookup", () => {
  assert.deepEqual(m.catalogFill({ id: 4, item_number: "6015650", name: "Lord Lilliput's Cottage",
    category: "building", series: null, year_issued: 2025, year_retired: null }),
  { catalog_id: 4, name: "Lord Lilliput's Cottage", item_number: "6015650", category: "building",
    year_introduced: 2025 });
});

test("discardChanges reverts to the server copy, or drops never-sent records", () => {
  let rec = m.editRecord(synced(), { storage_tub: "9" }, F);
  rec.error = { message: "deleted elsewhere" };
  const back = m.discardChanges(rec, F);
  assert.equal(back.local.storage_tub, "1");
  assert.deepEqual(back.dirty, {});
  assert.equal(back.error, null);
  assert.equal(m.isPending(back), false);
  const unsent = m.newLocalRecord("", "44444444-4444-4444-8444-444444444444", { name: "x" }, F);
  assert.equal(m.discardChanges(unsent, F), null);
});

const newRec = (values) => m.newLocalRecord("", "11111111-1111-4111-8111-111111111111",
  { name: "Mill", storage_tub: "1", condition_grade: null, notes: null, ...values }, F);

test("a fresh create keeps only edits made while the request was out", () => {
  const sent = { ...newRec().local };
  const rec = m.editRecord(newRec(), { notes: "typed during upload" }, F);
  const out = m.afterCreate(rec, sent, serverRow({ id: 9, notes: null }), F, true);
  assert.equal(out.id, 9);
  assert.deepEqual(out.dirty, { notes: null });
  assert.equal(out.local.notes, "typed during upload");
});

test("a retried create keeps edits made after the first attempt's reply was lost", () => {
  // First attempt stored tub "1"; the person then changed it to "4" and the retry sent that.
  let rec = m.markCreateSent(newRec(), newRec().local);
  rec = m.editRecord(rec, { storage_tub: "4" }, F);
  const sent = { ...rec.local };
  rec = m.markCreateSent(rec, sent);
  const out = m.afterCreate(rec, sent, serverRow({ id: 9, storage_tub: "1", condition_grade: null }), F, false);
  assert.equal(out.creates, null);
  assert.deepEqual(out.dirty, { storage_tub: "1" }); // still to send, based on what the server holds
  assert.equal(out.local.storage_tub, "4");
  assert.deepEqual(m.patchPayload(out), { base: { storage_tub: "1" }, changes: { storage_tub: "4" } });
});

test("a retried create doesn't resend values the server only reformatted", () => {
  const F2 = ["name", "price_paid", "year_introduced"];
  const rec = m.newLocalRecord("", "11111111-1111-4111-8111-111111111111",
    { name: "Mill  House", price_paid: "12", year_introduced: "1990" }, F2);
  const out = m.afterCreate(rec, { ...rec.local },
    { id: 9, version: 1, name: "Mill House", price_paid: "12.00", year_introduced: 1990 }, F2, false);
  assert.deepEqual(out.dirty, {});
  assert.deepEqual(out.local, { name: "Mill House", price_paid: "12.00", year_introduced: 1990 });
});

test("a snapshot that shows a lost create keeps the phone's later edits", () => {
  const rec = m.editRecord(m.markCreateSent(newRec(), newRec().local), { storage_tub: "4" }, F);
  const { put } = m.mergeSnapshot([rec], [serverRow({ id: 9, client_uuid: rec.client_uuid, storage_tub: "1",
    condition_grade: null })], F, "", null);
  assert.equal(put[0].key, rec.key);
  assert.equal(put[0].id, 9);
  assert.deepEqual(put[0].dirty, { storage_tub: "1" });
  assert.equal(put[0].local.storage_tub, "4");
});

test("a 409 caused by this phone's own lost write is re-based, not shown as a conflict", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2" }, F);
  rec = m.markSent(rec, m.patchPayload(rec).changes); // applied as version 2, reply lost
  rec = m.editRecord(rec, { storage_tub: "3" }, F);    // edited again before the retry
  const payload = m.patchPayload(rec);
  assert.deepEqual(payload, { base: { storage_tub: "1" }, changes: { storage_tub: "3" } });
  rec = m.markSent(rec, payload.changes);
  rec = m.afterConflict(rec, [{ field: "storage_tub", base: "1", mine: "3", theirs: "2" }],
    serverRow({ version: 2, storage_tub: "2" }), F);
  assert.equal(m.needsAttention(rec), false);
  assert.equal(rec.inflight, null);
  assert.deepEqual(m.patchPayload(rec), { base: { storage_tub: "2" }, changes: { storage_tub: "3" } });
});

test("own-write detection survives a snapshot arriving before the retry", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2" }, F);
  rec = m.markSent(rec, m.patchPayload(rec).changes);
  rec = m.mergeSnapshot([rec], [serverRow({ version: 2, storage_tub: "2" })], F, "", null).put[0];
  rec = m.editRecord(rec, { storage_tub: "3" }, F);
  rec = m.markSent(rec, m.patchPayload(rec).changes);
  assert.equal(rec.inflight.version, 1);
  rec = m.afterConflict(rec, [{ field: "storage_tub", base: "1", mine: "3", theirs: "2" }],
    serverRow({ version: 2, storage_tub: "2" }), F);
  assert.equal(m.needsAttention(rec), false);
});

test("a change from another device is still a conflict", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2" }, F);
  rec = m.markSent(rec, m.patchPayload(rec).changes);
  // two writes happened (version 3): not provably this phone's
  let out = m.afterConflict(rec, [{ field: "storage_tub", base: "1", mine: "2", theirs: "2x" }],
    serverRow({ version: 3, storage_tub: "2x" }), F);
  assert.equal(m.needsAttention(out), true);
  // one write, but with a value this phone never sent
  out = m.afterConflict(rec, [{ field: "storage_tub", base: "1", mine: "2", theirs: "9" }],
    serverRow({ version: 2, storage_tub: "9" }), F);
  assert.deepEqual(out.conflict.map((c) => c.theirs), ["9"]);
  // no patch was recorded as sent at all
  out = m.afterConflict(m.editRecord(synced(), { storage_tub: "2" }, F),
    [{ field: "storage_tub", base: "1", mine: "2", theirs: "2" }], serverRow({ version: 2, storage_tub: "2" }), F);
  assert.equal(m.needsAttention(out), true);
});

test("a successful patch or a discard clears the sent-patch record", () => {
  let rec = m.editRecord(synced(), { storage_tub: "2" }, F);
  const sent = m.patchPayload(rec).changes;
  rec = m.markSent(rec, sent);
  assert.equal(m.afterPatch(rec, sent, serverRow({ version: 2, storage_tub: "2" }), F).inflight, null);
  assert.equal(m.discardChanges(rec, F).inflight, null);
});

test("orphaned keeps the record (including a photo's blob) and flags it", () => {
  const blob = { size: 3 }; // stands in for a Blob
  const photo = { key: "p-1", itemKey: "c-gone", blob, error: null };
  const out = m.orphaned(photo);
  assert.equal(out.blob, blob);
  assert.match(out.error.message, /deleted on another device/);
  assert.equal(photo.error, null);
});

test("equivalent treats canonical forms alike but not real changes", () => {
  assert.equal(m.equivalent("12", "12.00"), true);
  assert.equal(m.equivalent(1990, "1990"), true);
  assert.equal(m.equivalent(" a  b ", "a b"), true);
  assert.equal(m.equivalent("", null), true);
  assert.equal(m.equivalent("12", "13"), false);
  assert.equal(m.equivalent("0", null), false);
  assert.equal(m.equivalent(false, null), false);
  assert.equal(m.equivalent("Tub 1", "Tub 2"), false);
});

test("after a lost create, a change made on another device is kept, not overwritten", () => {
  const rec = m.markCreateSent(newRec(), newRec().local); // the phone sent tub "1" and changed nothing since
  const server = serverRow({ id: 9, storage_tub: "6", condition_grade: null }); // the website then set tub 6
  assert.deepEqual(m.afterCreate(rec, rec.local, server, F, false).dirty, {});
  const snap = m.mergeSnapshot([rec], [{ ...server, client_uuid: rec.client_uuid }], F, "", null).put[0];
  assert.deepEqual(snap.dirty, {});
  assert.equal(snap.local.storage_tub, "6");
});

test("after a lost create, a field changed on both sides goes to the server as a conflict", () => {
  const rec = m.editRecord(m.markCreateSent(newRec(), newRec().local), { storage_tub: "4" }, F);
  const out = m.afterCreate(rec, rec.local, serverRow({ id: 9, storage_tub: "6", condition_grade: null }), F, false);
  // based on what the phone sent, so the server sees tub changed there too and reports it
  assert.deepEqual(m.patchPayload(out), { base: { storage_tub: "1" }, changes: { storage_tub: "4" } });
});

// db.upgrade only needs objectStoreNames/createObjectStore/indexNames/createIndex, so a small fake is enough.
import { upgrade } from "../../app/static/offline/db.mjs";

function fakeDb(existing) {
  const stores = {};
  const makeStore = (indexes) => {
    const names = new Set(indexes);
    return { indexNames: { contains: (n) => names.has(n) }, createIndex: (n) => { names.add(n); }, names };
  };
  Object.entries(existing).forEach(([name, indexes]) => { stores[name] = makeStore(indexes); });
  const created = [];
  const db = {
    objectStoreNames: { contains: (n) => n in stores },
    createObjectStore: (n) => {
      if (n in stores) throw new Error("ConstraintError: store " + n + " exists");
      created.push(n);
      stores[n] = makeStore([]);
      return stores[n];
    },
  };
  const tx = { objectStore: (n) => stores[n] };
  return { db, tx, stores, created };
}

test("a fresh database gets every store and index", () => {
  const { db, tx, stores, created } = fakeDb({});
  upgrade(db, tx);
  assert.deepEqual(created, ["items", "extras", "photos", "catalog", "meta"]);
  assert.equal(stores.extras.names.has("itemKey"), true);
  assert.equal(stores.photos.names.has("itemKey"), true);
});

test("upgrading a database that has the stores already adds only what's missing", () => {
  const { db, tx, stores, created } = fakeDb({ items: [], extras: ["itemKey"], photos: [], catalog: [] });
  upgrade(db, tx); // would throw "store exists" if it created stores unconditionally
  assert.deepEqual(created, ["meta"]);
  assert.equal(stores.photos.names.has("itemKey"), true);
});

test("fitWithin shrinks the long side to the limit and keeps the shape", () => {
  assert.deepEqual(m.fitWithin(4000, 3000, 2000), { width: 2000, height: 1500 });
  assert.deepEqual(m.fitWithin(3024, 4032, 2000), { width: 1500, height: 2000 });
  assert.deepEqual(m.fitWithin(8000, 10, 2000), { width: 2000, height: 3 });
  assert.equal(m.fitWithin(2000, 1000, 2000), null);
  assert.equal(m.fitWithin(640, 480, 2000), null);
  assert.equal(m.fitWithin(0, 480, 2000), null);
});

test("the phone's catalog search skips entries removed from the reference lists", () => {
  const entries = [
    { id: 1, item_number: "56.65005", name: "Fezziwig's Warehouse", listed: true },
    { id: 2, item_number: "56.65006", name: "Fezziwig's Old Shop", listed: false },
    { id: 3, item_number: "56.65007", name: "Fezziwig's Stable" }, // older copy without the flag
  ];
  assert.deepEqual(m.searchCatalog(entries, "Fezziwig").map((e) => e.id), [1, 3]);
});

test("list search: item numbers typed without the dot match, words never match on numbers", () => {
  for (const q of ["5655557", "56-55557", "56 55557", "56.55557", "55557"]) {
    assert.equal(m.itemNumberMatches("56.55557", q), true, q);
  }
  assert.equal(m.itemNumberMatches("56-58351", "5658351"), true);
  assert.equal(m.itemNumberMatches("56.51209", "12 days"), false); // a name search
  assert.equal(m.itemNumberMatches("56.51209", "1"), false); // one digit is too broad
  assert.equal(m.itemNumberMatches(null, "5655557"), false);
  assert.equal(m.itemNumberDigits("56-55557"), "5655557");
  assert.equal(m.itemNumberDigits("tub 3"), null);
});

test("owned count on the phone: that village's pieces linked to the entry, with the website's wording", () => {
  const items = [{ local: { catalog_id: 7 } }, { local: { catalog_id: "7", village: "dickens" } },
    { local: { catalog_id: 7, village: "holy-land" } }, { local: { catalog_id: 8 } }, { local: { catalog_id: null } }];
  assert.equal(m.ownedCount(items, 7, "dickens"), 2); // a piece from before villages is Dickens' Village
  assert.equal(m.ownedCount(items, 7, "holy-land"), 1);
  assert.equal(m.ownedCount(items, 9, "dickens"), 0);
  assert.equal(m.ownedCount(items, null, "dickens"), 0);
  assert.equal(m.ownedLabel(2), "You own 2");
  assert.equal(m.ownedNote(0), "");
  assert.equal(m.ownedNote(1), "You already own 1 of these. You can still add another.");
});

test("place paths, labels and pickers", () => {
  const t = m.placeTree([
    { id: 1, parent_id: null, name: "Garage", kind: null, is_display: false },
    { id: 2, parent_id: 1, name: "10", kind: "Cabinet", is_display: false },
    { id: 3, parent_id: 1, name: "2", kind: "Cabinet", is_display: false },
    { id: 4, parent_id: 3, name: "Drawer 3", kind: "Drawer", is_display: false },
    { id: 5, parent_id: null, name: "Mantel", kind: null, is_display: true },
  ]);
  assert.equal(t.pathText(4), "Garage › Cabinet 2 › Drawer 3");
  assert.equal(t.pathText(null), "");
  assert.equal(t.pathText(99), "");
  assert.deepEqual(t.options(false).map((o) => o.id), [1, 3, 4, 2]); // Cabinet 2 before Cabinet 10
  assert.deepEqual(t.options(true), [{ id: 5, text: "Mantel" }]);
  assert.equal(t.options().length, 5);
  assert.equal(m.placeLabel({ name: "3", kind: "Tub" }), "Tub 3");
  assert.equal(m.placeLabel({ name: "Tub 3", kind: "tub" }), "Tub 3");
});

test("a place loop in bad data does not hang", () => {
  const t = m.placeTree([{ id: 1, parent_id: 2, name: "A" }, { id: 2, parent_id: 1, name: "B" }]);
  assert.ok(t.path(1).length <= 2);
});

test("an edit an older app version left in Location/Tub/Tray is still sent", () => {
  const F = m.ITEM_FIELDS;
  const old = { key: "s-7", id: 7, client_uuid: null, server: { storage_tub: "1", version: 1 },
    local: { name: "Mill", storage_tub: "2" }, dirty: { storage_tub: "1" }, conflict: null, error: null };
  const merged = m.withServer(old, { id: 7, version: 2, name: "Mill", storage_place_id: 4, storage_tub: "1" }, F);
  assert.deepEqual(m.patchPayload(merged), { base: { storage_tub: "1" }, changes: { storage_tub: "2" } });
  const done = m.afterPatch(merged, { storage_tub: "2" }, { id: 7, version: 3, name: "Mill", storage_place_id: 9 }, F);
  assert.deepEqual(done.dirty, {});
  assert.equal(done.local.storage_place_id, 9);
});

test("villages: pieces and places without one are Dickens' Village", () => {
  assert.equal(m.villageOf({}), "dickens");
  assert.equal(m.villageOf({ village: "holy-land" }), "holy-land");
  assert.ok(m.ITEM_FIELDS.includes("village"));
});

test("place options can be limited to one village", () => {
  const tree = m.placeTree([
    { id: 1, parent_id: null, name: "Garage", kind: null, is_display: false },            // from before villages
    { id: 2, parent_id: 1, name: "1", kind: "Tub", is_display: false },
    { id: 3, parent_id: null, name: "Garage", kind: null, is_display: false, village: "holy-land" },
    { id: 4, parent_id: 3, name: "1", kind: "Tub", is_display: false, village: "holy-land" },
    { id: 5, parent_id: null, name: "Mantel", kind: null, is_display: true, village: "holy-land" },
  ]);
  assert.deepEqual(tree.options(false, "dickens").map((o) => o.id), [1, 2]);
  assert.deepEqual(tree.options(false, "holy-land").map((o) => o.id), [3, 4]);
  assert.deepEqual(tree.options(true, "holy-land").map((o) => o.id), [5]);
  assert.equal(tree.options(false).length, 4);
});

test("catalog search keeps a village's lists and the lists for every village", () => {
  const entries = [
    { id: 1, item_number: "56.59757", name: "Little Town Of Bethlehem", village: "holy-land" },
    { id: 2, item_number: "56.65005", name: "Christmas Carol Cottage", village: "dickens" },
    { id: 3, item_number: "56.59960", name: "Village Double Street Lamps", village: null },
  ];
  assert.deepEqual(m.searchCatalog(entries, "56.5", 15, "holy-land").map((e) => e.id), [1, 3]);
  assert.deepEqual(m.searchCatalog(entries, "56.", 15, "dickens").map((e) => e.id), [3, 2]);
  assert.deepEqual(m.searchCatalog(entries, "56.").map((e) => e.id).sort(), [1, 2, 3]);
});

// ---- photo captions edited on the phone ----
const withPhotos = (...photos) => ({ key: "s-7", id: 7, photos });

test("editing a caption records what it started from, once", () => {
  let rec = withPhotos({ id: 1, client_uuid: null, caption: "Front" });
  rec = m.editPhotoCaption(rec, 1, "  Front,   lamp lit ");
  rec = m.editPhotoCaption(rec, 1, "Front, lamp lit, snow");
  assert.deepEqual(rec.photos[0], { id: 1, client_uuid: null, caption: "Front, lamp lit, snow", captionBase: "Front" });
  assert.deepEqual(m.captionCounts(rec), { pending: 1, attention: 0 });
  assert.deepEqual(m.captionPayload(rec.photos[0]), { base: "Front", caption: "Front, lamp lit, snow" });
  // changing it back means nothing to send
  rec = m.editPhotoCaption(rec, 1, "Front ");
  assert.equal("captionBase" in rec.photos[0], false);
  assert.deepEqual(m.captionCounts(rec), { pending: 0, attention: 0 });
});

test("clearing a caption sends null", () => {
  const rec = m.editPhotoCaption(withPhotos({ id: 1, caption: "Front" }), 1, "   ");
  assert.deepEqual(m.captionPayload(rec.photos[0]), { base: "Front", caption: null });
});

test("a saved caption takes the server's form, unless edited again meanwhile", () => {
  let rec = m.editPhotoCaption(withPhotos({ id: 1, caption: null }), 1, "Front");
  const saved = m.afterCaptionSaved(rec, 1, "Front", { id: 1, caption: "Front" });
  assert.deepEqual(saved.photos[0], { id: 1, caption: "Front" });
  rec = m.editPhotoCaption(rec, 1, "Back");   // typed again while the request was out
  const later = m.afterCaptionSaved(rec, 1, "Front", { id: 1, caption: "Front" });
  assert.deepEqual(later.photos[0], { id: 1, caption: "Back", captionBase: "Front" });
});

test("a conflict needs attention and either choice resolves it", () => {
  let rec = m.editPhotoCaption(withPhotos({ id: 1, caption: null }), 1, "Mine");
  rec = m.afterCaptionConflict(rec, 1, { id: 1, caption: "Theirs" });
  assert.deepEqual(m.captionCounts(rec), { pending: 0, attention: 1 });
  assert.deepEqual(rec.photos[0].captionConflict, { mine: "Mine", theirs: "Theirs" });
  const keepMine = m.resolveCaption(rec, 1, "mine");
  assert.deepEqual(m.captionPayload(keepMine.photos[0]), { base: "Theirs", caption: "Mine" });
  assert.deepEqual(m.captionCounts(keepMine), { pending: 1, attention: 0 });
  const takeTheirs = m.resolveCaption(rec, 1, "theirs");
  assert.deepEqual(takeTheirs.photos[0], { id: 1, caption: "Theirs" });
});

test("a snapshot keeps waiting captions and drops photos deleted elsewhere", () => {
  const local = [
    { id: 1, caption: "Mine", captionBase: null },
    { id: 2, caption: "Old" },
    { id: 3, caption: "Gone soon", captionBase: "x" },
  ];
  const server = [{ id: 1, client_uuid: null, caption: null }, { id: 2, client_uuid: null, caption: "Changed elsewhere" },
    { id: 4, client_uuid: "u", caption: "New" }];
  assert.deepEqual(m.mergePhotoCaptions(local, server), [
    { id: 1, client_uuid: null, caption: "Mine", captionBase: null },
    { id: 2, client_uuid: null, caption: "Changed elsewhere" },
    { id: 4, client_uuid: "u", caption: "New" },
  ]);
  // once the server has the phone's caption, nothing is left to send
  assert.deepEqual(m.mergePhotoCaptions(local, [{ id: 1, caption: "Mine" }]), [{ id: 1, client_uuid: null, caption: "Mine" }]);
});

test("an uploaded photo's entry keeps a caption the retried upload didn't store", () => {
  assert.deepEqual(m.uploadedPhotoEntry({ id: 9, client_uuid: "u", caption: "Back" }, " Back "),
    { id: 9, client_uuid: "u", caption: "Back" });
  assert.deepEqual(m.uploadedPhotoEntry({ id: 9, client_uuid: "u", caption: "Back" }, "Back, snow"),
    { id: 9, client_uuid: "u", caption: "Back, snow", captionBase: "Back" });
  assert.deepEqual(m.uploadedPhotoEntry({ id: 9, client_uuid: "u" }, ""), { id: 9, client_uuid: "u", caption: null });
});

test("NFC write errors read as plain advice", async () => {
  const { writeErrorText } = await import("../../app/static/nfc.mjs");
  assert.match(writeErrorText({ name: "AbortError" }), /30 seconds/);
  assert.match(writeErrorText({ name: "NotAllowedError" }), /Turn on NFC/);
  assert.match(writeErrorText({ name: "Other", message: "boom" }), /boom/);
  assert.match(writeErrorText(null), /Couldn't write/);
});
