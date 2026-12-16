// @/components/ui/card: Card, CardHeader, CardTitle (a heading), CardDescription, CardAction, CardContent, CardFooter.
(function (lib) {
  "use strict";
  lib.define("card", {
    Card: lib.styled("div", "cui-card", "Card"),
    CardHeader: lib.styled("div", "cui-card-header", "CardHeader"),
    CardTitle: lib.styled("h3", "cui-card-title", "CardTitle"),
    CardDescription: lib.styled("p", "cui-card-description", "CardDescription"),
    CardAction: lib.styled("div", "cui-card-action", "CardAction"),
    CardContent: lib.styled("div", "cui-card-content", "CardContent"),
    CardFooter: lib.styled("div", "cui-card-footer", "CardFooter")
  });
})(window.CarlEgidUI.lib);
