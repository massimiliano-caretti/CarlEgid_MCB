// @/components/ui/input-otp: InputOTP (input-otp's props: maxLength, value, onChange, onComplete, pattern (as
// REGEXP_ONLY_DIGITS from "input-otp"), disabled, containerClassName...), InputOTPGroup, InputOTPSlot (index: the
// character it shows, the caret when it is the active one) and InputOTPSeparator, shadcn/ui's one-time code field on
// the vendored input-otp. One real <input> (autocomplete one-time-code, so a code from a message fills it) takes the
// typing, pasting, arrows and Backspace; the slots only draw it and are hidden from screen readers.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, otp = window.InputOTP;

  var InputOTP = React.forwardRef(function InputOTP(props, ref) {
    return h(otp.OTPInput, Object.assign(lib.without(props, ["containerClassName"]), {
      ref: ref, "data-slot": "input-otp", containerClassName: lib.cn("cui-otp", props.containerClassName),
      className: lib.cn("cui-otp-input", props.className)
    }));
  });

  var InputOTPSlot = React.forwardRef(function InputOTPSlot(props, ref) {
    var context = React.useContext(otp.OTPInputContext), slot = (context && context.slots[props.index]) || {};
    var shown = slot.char != null ? slot.char
      : slot.placeholderChar != null ? h("span", { className: "cui-otp-placeholder" }, slot.placeholderChar) : null;
    return h("div", Object.assign(lib.without(props, ["index"]), {
      ref: ref, "data-slot": "input-otp-slot", "data-active": !!slot.isActive, "aria-hidden": "true",
      className: lib.cn("cui-otp-slot", props.className)
    }), shown, slot.hasFakeCaret ? h("div", { className: "cui-otp-caret-box" }, h("div", { className: "cui-otp-caret" }))
      : null);
  });

  var InputOTPSeparator = React.forwardRef(function InputOTPSeparator(props, ref) {
    return h("div", Object.assign({}, props, {
      ref: ref, role: "separator", "data-slot": "input-otp-separator", className: lib.cn("cui-otp-separator", props.className)
    }), h(lib.Icon, { name: "minus" }));
  });

  lib.define("input-otp", {
    InputOTP: InputOTP, InputOTPGroup: lib.styled("div", "cui-otp-group", "InputOTPGroup", { "data-slot": "input-otp-group" }),
    InputOTPSlot: InputOTPSlot, InputOTPSeparator: InputOTPSeparator
  });
})(window.CarlEgidUI.lib);
