// does: uniqueness constraint on Item.key
// params: none
// mode: write
CREATE CONSTRAINT item_key IF NOT EXISTS FOR (i:Item) REQUIRE i.key IS UNIQUE
