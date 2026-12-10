-- 0012_tags: tags (QR labels and NFC tags) that point at a piece, an extra or a
-- storage place.
--   code     : the random code printed on the label and stored on the NFC tag,
--              in the link https://<your server>/t/<code>. Upper-case letters
--              and digits, without 0/O, 1/I/L, so it can be typed from a label.
--   item_id, extra_id, place_id : what the tag is on. At most one is set (the
--              app enforces this); none set means a blank tag waiting to be
--              attached. Deleting a piece, extra or place keeps its tags as
--              blank tags, since the sticker still exists and can be reused.
--   note     : where the tag is stuck, e.g. "Foam insert", "Box", "Underneath".
-- Idempotent: CREATE TABLE IF NOT EXISTS.

CREATE TABLE IF NOT EXISTS tags (
    id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
    code       CHAR(8) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    item_id    INT UNSIGNED NULL,
    extra_id   INT UNSIGNED NULL,
    place_id   INT UNSIGNED NULL,
    note       VARCHAR(60) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_tags_code (code),
    KEY idx_tags_item (item_id),
    KEY idx_tags_extra (extra_id),
    KEY idx_tags_place (place_id),
    CONSTRAINT fk_tags_item FOREIGN KEY (item_id) REFERENCES items (id) ON DELETE SET NULL,
    CONSTRAINT fk_tags_extra FOREIGN KEY (extra_id) REFERENCES item_extras (id) ON DELETE SET NULL,
    CONSTRAINT fk_tags_place FOREIGN KEY (place_id) REFERENCES storage_places (id) ON DELETE SET NULL
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci;
