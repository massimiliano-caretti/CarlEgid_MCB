// @/components/ui/carousel: Carousel (orientation horizontal | vertical, opts and plugins for embla, setApi gets the
// embla API), CarouselContent, CarouselItem (role="group", a slide), CarouselPrevious and CarouselNext (buttons named
// in the page's language, disabled at the ends), shadcn/ui's carousel on the vendored embla-carousel-react. The
// region (role="region", aria-roledescription="carousel") moves with the Left / Right arrows (Up / Down when vertical)
// from anywhere inside it.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null), useEmbla = window.EmblaCarouselReact;
  var ARROWS = { left: "m12 19-7-7 7-7M19 12H5", right: "M5 12h14m-7-7 7 7-7 7" };

  function useCarousel() {
    var found = React.useContext(Ctx);
    if (!found) throw new Error("useCarousel must be used within a <Carousel />");
    return found;
  }

  var Carousel = React.forwardRef(function Carousel(props, ref) {
    var orientation = props.orientation || (props.opts && props.opts.axis === "y" ? "vertical" : "horizontal");
    var embla = useEmbla(Object.assign({}, props.opts, { axis: orientation === "horizontal" ? "x" : "y" }), props.plugins);
    var viewport = embla[0], api = embla[1];
    var can = React.useState({ prev: false, next: false });
    var onSelect = React.useCallback(function (found) {
      if (found) can[1]({ prev: found.canScrollPrev(), next: found.canScrollNext() });
    }, []);
    var scrollPrev = React.useCallback(function () { if (api) api.scrollPrev(); }, [api]);
    var scrollNext = React.useCallback(function () { if (api) api.scrollNext(); }, [api]);
    var back = orientation === "horizontal" ? "ArrowLeft" : "ArrowUp";
    var forward = orientation === "horizontal" ? "ArrowRight" : "ArrowDown";
    function onKeyDownCapture(event) {
      if (event.key === back) { event.preventDefault(); scrollPrev(); }
      else if (event.key === forward) { event.preventDefault(); scrollNext(); }
    }
    React.useEffect(function () { if (api && props.setApi) props.setApi(api); }, [api, props.setApi]);
    React.useEffect(function () {
      if (!api) return undefined;
      onSelect(api);
      api.on("reInit", onSelect);
      api.on("select", onSelect);
      return function () { api.off("reInit", onSelect); api.off("select", onSelect); };
    }, [api, onSelect]);
    var context = {
      carouselRef: viewport, api: api, opts: props.opts, orientation: orientation, scrollPrev: scrollPrev,
      scrollNext: scrollNext, canScrollPrev: can[0].prev, canScrollNext: can[0].next
    };
    return h(Ctx.Provider, { value: context }, h("div", Object.assign(
      lib.without(props, ["orientation", "opts", "setApi", "plugins", "className"]), {
        ref: ref, className: lib.cn("cui-carousel", "cui-carousel-" + orientation, props.className), role: "region",
        "aria-roledescription": "carousel", "data-slot": "carousel",
        onKeyDownCapture: lib.chain(props.onKeyDownCapture, onKeyDownCapture)
      })));
  });

  var CarouselContent = React.forwardRef(function CarouselContent(props, ref) {
    var carousel = useCarousel();
    return h("div", { ref: carousel.carouselRef, className: "cui-carousel-viewport", "data-slot": "carousel-content" },
      h("div", Object.assign({}, props, { ref: ref, className: lib.cn("cui-carousel-track", props.className) })));
  });

  var CarouselItem = React.forwardRef(function CarouselItem(props, ref) {
    return h("div", Object.assign({ role: "group", "aria-roledescription": "slide" }, props, {
      ref: ref, "data-slot": "carousel-item", className: lib.cn("cui-carousel-item", props.className)
    }));
  });

  function arrow(which, label) {
    return React.forwardRef(function (props, ref) {
      var carousel = useCarousel(), Button = window.CarlEgidUI.button.Button, previous = which === "left";
      return h(Button, Object.assign({ variant: "outline", size: "icon" }, lib.without(props, ["className", "children"]), {
        ref: ref, "data-slot": previous ? "carousel-previous" : "carousel-next",
        className: lib.cn("cui-carousel-arrow", previous ? "cui-carousel-prev" : "cui-carousel-next", props.className),
        disabled: previous ? !carousel.canScrollPrev : !carousel.canScrollNext,
        onClick: lib.chain(props.onClick, previous ? carousel.scrollPrev : carousel.scrollNext)
      }), props.children || h("svg", {
        className: "cui-icon", viewBox: "0 0 24 24", width: 16, height: 16, fill: "none", stroke: "currentColor",
        strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", focusable: "false"
      }, h("path", { d: ARROWS[which] })), h("span", { className: "cui-sr" }, lib.t(label)));
    });
  }

  lib.define("carousel", {
    Carousel: Carousel, CarouselContent: CarouselContent, CarouselItem: CarouselItem,
    CarouselPrevious: arrow("left", "Previous slide"), CarouselNext: arrow("right", "Next slide")
  });
})(window.CarlEgidUI.lib);
