// does: index on Item.label
// params: none
// mode: write
CREATE INDEX item_label IF NOT EXISTS FOR (i:Item) ON (i.label)
