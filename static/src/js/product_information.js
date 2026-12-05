/** @odoo-module */

import { Component, useState, useEffect } from "@odoo/owl";
import { usePos } from "@point_of_sale/app/store/pos_hook";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { ProductsWidget } from "@point_of_sale/app/screens/product_screen/product_list/product_list";
import { PosStore } from "@point_of_sale/app/store/pos_store";
import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

export class ProductInformationButton extends Component {
    static template = "kio_pos_product_exchange.ProductInformationButton";
    static props = {};

    setup() {
        this.pos = usePos();
        this.popup = useService("popup");
    }

    click() {
        this.popup.add(CrossBranchProductInformationPopup);
    }
}

/**
 * Shared branch-wise stock table. Shows positive-stock branches by default
 * with a "Show All Warehouses" toggle; each row reports the branch, the
 * available quantity (On Hand - Reserved) and a stock status.
 */
export class WarehouseStockList extends Component {
    static template = "kio_pos_product_exchange.WarehouseStockList";
    static props = {
        stockByWarehouse: { type: Array, required: true },
    };

    setup() {
        this.state = useState({
            showAllWarehouses: false,
        });
    }

    get visibleWarehouses() {
        const warehouses = this.props.stockByWarehouse || [];
        if (this.state.showAllWarehouses) {
            return warehouses;
        }
        return warehouses.filter((stock) => Number(stock.available_qty || 0) > 0);
    }

    get hiddenWarehouseCount() {
        const warehouses = this.props.stockByWarehouse || [];
        if (this.state.showAllWarehouses) {
            return 0;
        }
        return warehouses.filter((stock) => Number(stock.available_qty || 0) <= 0).length;
    }

    toggleShowAllWarehouses() {
        this.state.showAllWarehouses = !this.state.showAllWarehouses;
    }

    formatQuantity(quantity) {
        return Number(quantity || 0).toLocaleString(undefined, { maximumFractionDigits: 3 });
    }
}

export class CrossBranchProductInformationPopup extends AbstractAwaitablePopup {
    static template = "kio_pos_product_exchange.CrossBranchProductInformationPopup";
    static components = { WarehouseStockList };
    static defaultProps = {
        title: _t("Product Information"),
        confirmKey: false,
        cancelKey: "Escape",
    };

    setup() {
        super.setup();
        this.pos = usePos();
        this.orm = useService("orm");
        this.state = useState({
            query: "",
            products: [],
            searched: false,
            loading: false,
            error: "",
        });
    }

    onQueryInput(event) {
        this.state.query = event.target.value;
    }

    async search() {
        const query = this.state.query.trim();
        this.state.searched = true;
        this.state.error = "";
        if (!query) {
            this.state.products = [];
            return;
        }

        this.state.loading = true;
        try {
            this.state.products = await this.orm.call(
                "pos.session",
                "search_cross_branch_product_information",
                [this.pos.pos_session.id, query]
            );
        } catch (error) {
            this.state.products = [];
            this.state.error = error.data?.message || error.message || _t("Unable to search products.");
        } finally {
            this.state.loading = false;
        }
    }
}

/**
 * Read-only single-product branch stock popup, opened from the product card
 * information icon.
 */
export class CrossBranchProductStockPopup extends AbstractAwaitablePopup {
    static template = "kio_pos_product_exchange.CrossBranchProductStockPopup";
    static components = { WarehouseStockList };
    static defaultProps = {
        title: _t("Stock by Branch"),
        confirmKey: false,
        cancelKey: "Escape",
    };

    setup() {
        super.setup();
        this.pos = usePos();
        this.orm = useService("orm");
        this.state = useState({
            loading: true,
            error: "",
            info: null,
        });
        useEffect(() => {
            this.loadInfo();
        }, () => []);
    }

    async loadInfo() {
        try {
            this.state.info = await this.orm.call(
                "pos.session",
                "get_product_branch_stock_information",
                [this.pos.pos_session.id, this.props.product.id]
            );
        } catch (error) {
            this.state.error =
                error.data?.message || error.message || _t("Unable to load branch stock information.");
        } finally {
            this.state.loading = false;
        }
    }

    formatQuantity(quantity) {
        return Number(quantity || 0).toLocaleString(undefined, { maximumFractionDigits: 3 });
    }
}

patch(ProductsWidget.prototype, {
    setup() {
        super.setup(...arguments);
        this._crossBranchFetched = new Set();
        // Ids of products that only entered the POS database through the
        // cross-branch typeahead below.  They are searchable while a
        // search word is active, but must disappear from the normal
        // (empty-search) grid again — without being removed from the POS
        // database, where orders/refunds may still reference them.  See
        // the productsToDisplay getter patched further down.
        this._crossBranchProductIds = new Set();
        // Typeahead for products that are out of stock in this branch but
        // available in another authorised branch. The products are loaded into
        // the POS database (like "Search more" does) so the normal search box
        // can find them. They remain unsellable in this branch.
        useEffect(
            () => {
                const word = this.searchWord;
                if (!word) {
                    // Search cleared (X button, Backspace, Delete, ...):
                    // the productsToDisplay getter below now excludes the
                    // temporary cross-branch products again.  Refreshing
                    // the category makes the widget re-render right away
                    // instead of waiting for the next interaction.
                    if (this._crossBranchProductIds?.size) {
                        this.updateProductList();
                    }
                    return;
                }
                if (
                    word.length >= 2 &&
                    !this._crossBranchFetched.has(word)
                ) {
                    this._crossBranchFetched.add(word);
                    this.loadCrossBranchProducts(word);
                }
            },
            () => [this.searchWord]
        );
    },

    get productsToDisplay() {
        const products = super.productsToDisplay;
        // While searching, cross-branch products stay visible.  With an
        // empty search word the normal grid is shown and temporarily
        // loaded cross-branch products are hidden again — unless they
        // were loaded independently through the normal flow (initial
        // POS load or "Search more"), in which case they are not in
        // _crossBranchProductIds anymore (see loadProductFromDB below)
        // or never were (already in the POS database when fetched).
        // Products are only hidden from this list; they are never
        // removed from the POS database.
        if (this.searchWord || !this._crossBranchProductIds?.size) {
            return products;
        }
        return products.filter(
            (product) => !this._crossBranchProductIds.has(product.id)
        );
    },

    async loadCrossBranchProducts(word) {
        let products;
        try {
            products = await this.orm.call(
                "pos.session",
                "get_cross_branch_pos_products",
                [this.pos.pos_session.id, word]
            );
        } catch (error) {
            // Allow a later retry of the very same keyword.
            this._crossBranchFetched.delete(word);
            console.warn("Cross-branch product search failed", error);
            this.notification?.add?.(
                _t("Could not load products available in other branches."),
                3000
            );
            return;
        }
        if (products && products.length) {
            // Remember which products are new to the POS database because
            // of this typeahead (db.add_products silently skips products
            // that are already loaded, and those qualify under the normal
            // visibility rules and must never be hidden).
            for (const product of products) {
                if (!this.pos.db.get_product_by_id(product.id)) {
                    this._crossBranchProductIds.add(product.id);
                }
            }
            this.pos._loadProductProduct(products);
            // A response arriving after the search was cleared or changed
            // must not resurrect the search view: only refresh the grid
            // when this word is still the current search word.  The
            // products just loaded stay hidden by the getter above while
            // the search word is empty, and become visible again if the
            // same word is searched again (no new RPC needed).
            if (this.searchWord === word) {
                this.updateProductList();
            }
        }
    },

    async loadProductFromDB() {
        const productIds = await super.loadProductFromDB(...arguments);
        // Products loaded through the standard "Search more" flow
        // qualify under the normal visibility rules, even if the same
        // product had first arrived through the cross-branch typeahead.
        if (Array.isArray(productIds) && this._crossBranchProductIds?.size) {
            for (const productId of productIds) {
                this._crossBranchProductIds.delete(productId);
            }
        }
        return productIds;
    },

    async onProductInfoClick(product) {
        this.popup.add(CrossBranchProductStockPopup, { product });
    },
});

patch(PosStore.prototype, {
    async addProductToCurrentOrder(product, options = {}) {
        if (Number.isInteger(product)) {
            product = this.db.get_product_by_id(product);
        }
        // Products fetched only because they have stock in another branch are
        // searchable, but must never be sold from this branch's POS.
        const localQty = product?.kio_cross_branch_local_qty;
        if (
            product &&
            localQty !== undefined &&
            localQty !== null &&
            Number.isFinite(Number(localQty)) &&
            Number(localQty) <= 0
        ) {
            let body = _t(
                "%s is out of stock in this branch and cannot be sold here.",
                product.display_name
            );
            if (product.kio_cross_branch_availability) {
                body += "\n" + _t("Available at: %s", product.kio_cross_branch_availability);
            }
            await this.popup.add(ErrorPopup, {
                title: _t("Out of Stock in This Branch"),
                body,
            });
            return;
        }
        return super.addProductToCurrentOrder(product, options);
    },
});

ProductScreen.addControlButton({
    component: ProductInformationButton,
    position: ["after", "RefundButton"],
    condition: function () {
        return true;
    },
});
