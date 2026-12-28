-- Rollback for 0012_tags: drops the tags table. Printed labels and written NFC
-- tags stop working (their links answer "not found"); nothing else changes.

DROP TABLE IF EXISTS tags;
