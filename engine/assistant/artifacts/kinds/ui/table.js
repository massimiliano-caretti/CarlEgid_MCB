// @/components/ui/table: Table (scrolls sideways in its own box), TableHeader, TableBody, TableFooter, TableRow,
// TableHead, TableCell, TableCaption.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var Table = React.forwardRef(function Table(props, ref) {
    return h("div", { className: "cui-table-wrap" },
      h("table", Object.assign({}, props, { ref: ref, className: lib.cn("cui-table", props.className) })));
  });
  lib.define("table", {
    Table: Table,
    TableHeader: lib.styled("thead", "cui-thead", "TableHeader"),
    TableBody: lib.styled("tbody", "cui-tbody", "TableBody"),
    TableFooter: lib.styled("tfoot", "cui-tfoot", "TableFooter"),
    TableRow: lib.styled("tr", "cui-tr", "TableRow"),
    TableHead: lib.styled("th", "cui-th", "TableHead"),
    TableCell: lib.styled("td", "cui-td", "TableCell"),
    TableCaption: lib.styled("caption", "cui-caption", "TableCaption")
  });
})(window.CarlEgidUI.lib);
