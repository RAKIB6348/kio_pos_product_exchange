/** @odoo-module */

import { ProductsWidget } from "@point_of_sale/app/screens/product_screen/product_list/product_list";

QUnit.module("POS Product Exchange Cross-Branch Search", () => {
    function makeWidget() {
        const widget = {
            searchWord: "",
            _crossBranchFetched: new Set(),
            _crossBranchProductIds: new Set(),
            _searchResults: [],
            _normalProducts: [],
            _loadedIntoDb: [],
            _updateCalls: 0,
            _notifications: [],
            state: { currentOffset: 0, previousSearchWord: "" },
            getProductListToNotDisplay: () => [],
            updateProductList() {
                this._updateCalls++;
            },
            notification: {
                add: (...args) => widget._notifications.push(args),
            },
            orm: {
                call: async () => widget._rpcResult,
            },
            pos: {
                pos_session: { id: 1 },
                config: { tip_product_id: false },
                searchProductWord: "",
                selectedCategoryId: 0,
                setSelectedCategoryId(id) {
                    this.selectedCategoryId = id;
                },
                db: {
                    get_product_by_category: () => widget._normalProducts,
                    search_product_in_category: () => widget._searchResults,
                    get_product_by_id: (id) =>
                        widget._loadedIntoDb.some((product) => product.id === id)
                            ? { id }
                            : undefined,
                },
                _loadProductProduct: (products) => {
                    widget._loadedIntoDb.push(...products);
                },
                _addProducts: async () => {},
            },
        };
        return widget;
    }

    function displayedProducts(widget) {
        const descriptor = Object.getOwnPropertyDescriptor(
            ProductsWidget.prototype,
            "productsToDisplay"
        );
        return descriptor.get.call(widget);
    }

    QUnit.test("temporary cross-branch products are hidden when search is empty", async (assert) => {
        const widget = makeWidget();
        widget._crossBranchProductIds = new Set([2]);
        widget._normalProducts = [
            { id: 1, display_name: "Normal Product" },
            { id: 2, display_name: "Cross-Branch Product" },
        ];
        assert.deepEqual(
            displayedProducts(widget).map((product) => product.id),
            [1],
            "empty search shows only the normal product list"
        );

        widget.searchWord = "ab";
        widget._searchResults = [
            { id: 2, display_name: "Cross-Branch Product" },
        ];
        assert.deepEqual(
            displayedProducts(widget).map((product) => product.id),
            [2],
            "active search still shows the cross-branch product"
        );
    });

    QUnit.test("only products newly added by the typeahead become temporary", async (assert) => {
        const widget = makeWidget();
        widget.searchWord = "ab";
        widget.pos.searchProductWord = "ab";
        widget._loadedIntoDb = [{ id: 1 }]; // already in the POS database
        widget._rpcResult = [{ id: 1 }, { id: 2 }];
        await ProductsWidget.prototype.loadCrossBranchProducts.call(widget, "ab");
        assert.deepEqual(
            [...widget._crossBranchProductIds],
            [2],
            "previously known product is not temporary, the new one is"
        );
        assert.equal(widget._updateCalls, 1, "grid refreshed while word is current");
    });

    QUnit.test("late RPC response after clearing does not refresh the grid", async (assert) => {
        const widget = makeWidget();
        widget.searchWord = "ab";
        widget.pos.searchProductWord = "ab";
        let resolveRpc;
        widget.orm.call = () =>
            new Promise((resolve) => {
                resolveRpc = resolve;
            });
        const pending = ProductsWidget.prototype.loadCrossBranchProducts.call(
            widget,
            "ab"
        );
        // User clears the search while the RPC is in flight.
        widget.searchWord = "";
        widget.pos.searchProductWord = "";
        resolveRpc([{ id: 9 }]);
        await pending;

        assert.equal(widget._updateCalls, 0, "no grid refresh from the late response");
        assert.deepEqual(
            [...widget._crossBranchProductIds],
            [9],
            "late product is loaded into the DB but tracked as temporary"
        );

        // Hidden while search is empty...
        widget._normalProducts = [
            { id: 1, display_name: "Normal Product" },
            { id: 9, display_name: "Late Product" },
        ];
        assert.deepEqual(
            displayedProducts(widget).map((product) => product.id),
            [1],
            "late product stays out of the normal grid"
        );

        // ...and visible again when the same word is searched again,
        // without any new RPC (product retained in the POS database and
        // the word retained in the fetched cache).
        widget._crossBranchFetched.add("ab");
        widget.searchWord = "ab";
        widget._searchResults = [{ id: 9, display_name: "Late Product" }];
        assert.ok(widget._loadedIntoDb.some((product) => product.id === 9));
        assert.deepEqual(
            displayedProducts(widget).map((product) => product.id),
            [9],
            "repeated search for the same keyword shows it again"
        );
    });

    QUnit.test("failed RPC allows retrying the same keyword", async (assert) => {
        const widget = makeWidget();
        widget._crossBranchFetched.add("ab");
        widget.orm.call = async () => {
            throw new Error("network down");
        };
        await ProductsWidget.prototype.loadCrossBranchProducts.call(widget, "ab");
        assert.notOk(
            widget._crossBranchFetched.has("ab"),
            "word removed from the fetched cache so it can be retried"
        );
        assert.equal(widget._notifications.length, 1);
    });

    QUnit.test("Search More load removes the temporary marker", async (assert) => {
        const widget = makeWidget();
        widget.searchWord = "ab";
        widget.pos.searchProductWord = "ab";
        widget._crossBranchProductIds = new Set([5, 6]);
        widget.orm.call = async () => [5];
        const result = await ProductsWidget.prototype.loadProductFromDB.call(widget);
        assert.deepEqual(result, [5]);
        assert.notOk(
            widget._crossBranchProductIds.has(5),
            "product loaded via Search More qualifies normally"
        );
        assert.ok(
            widget._crossBranchProductIds.has(6),
            "other temporary products stay temporary"
        );
    });
});
