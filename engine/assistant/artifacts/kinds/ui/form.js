// @/components/ui/form: Form (react-hook-form's FormProvider: <Form {...form}>), FormField (its Controller: control,
// name, rules, defaultValue, render={({ field }) => ...}), FormItem, FormLabel (names the control, the error colour),
// FormControl (gives the one control inside it its id, aria-invalid and aria-describedby: the description, then the
// message), FormDescription, FormMessage (the field's error; a rule given without a message says Required or Invalid
// in the page's language) and useFormField, shadcn/ui's form on the vendored react-hook-form (useForm, useFieldArray,
// useWatch... come from "react-hook-form"). Validation is FormField's rules (required, min, max, minLength, maxLength,
// pattern, validate): no schema library is vendored.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, RHF = window.ReactHookForm;
  var FieldContext = React.createContext(null), ItemContext = React.createContext(null);

  function FormField(props) {
    var value = React.useMemo(function () { return { name: props.name }; }, [props.name]);
    return h(FieldContext.Provider, { value: value }, h(RHF.Controller, props));
  }

  function useFormField() {
    var field = React.useContext(FieldContext), item = React.useContext(ItemContext) || {};
    var form = RHF.useFormContext();
    var state = RHF.useFormState({ name: field ? field.name : "" });
    if (!field) throw new Error("useFormField should be used within <FormField>");
    var id = item.id || lib.idPart(field.name);
    return Object.assign({
      id: id, name: field.name, formItemId: id + "-form-item", formDescriptionId: id + "-form-item-description",
      formMessageId: id + "-form-item-message"
    }, form.getFieldState(field.name, state));
  }

  var FormItem = React.forwardRef(function FormItem(props, ref) {
    var id = lib.idPart(React.useId()), value = React.useMemo(function () { return { id: id }; }, [id]);
    return h(ItemContext.Provider, { value: value }, h("div", Object.assign({}, props, {
      ref: ref, "data-slot": "form-item", className: lib.cn("cui-form-item", props.className)
    })));
  });

  var FormLabel = React.forwardRef(function FormLabel(props, ref) {
    var found = useFormField(), Label = window.CarlEgidUI.label.Label;
    return h(Label, Object.assign({ htmlFor: found.formItemId }, props, {
      ref: ref, "data-slot": "form-label", "data-error": !!found.error,
      className: lib.cn(found.error && "cui-form-error", props.className)
    }));
  });

  var FormControl = React.forwardRef(function FormControl(props, ref) {
    var found = useFormField();
    return h(lib.Slot, Object.assign({
      "data-slot": "form-control", id: found.formItemId, "aria-invalid": !!found.error,
      "aria-describedby": found.error ? found.formDescriptionId + " " + found.formMessageId : found.formDescriptionId
    }, props, { ref: ref }));
  });

  var FormDescription = React.forwardRef(function FormDescription(props, ref) {
    var found = useFormField();
    return h("p", Object.assign({}, props, {
      ref: ref, id: found.formDescriptionId, "data-slot": "form-description",
      className: lib.cn("cui-form-description", props.className)
    }));
  });

  var FormMessage = React.forwardRef(function FormMessage(props, ref) {
    var found = useFormField(), error = found.error;
    var body = error ? (error.message ? String(error.message) : lib.t(error.type === "required" ? "Required" : "Invalid"))
      : props.children;
    if (!body) return null;
    return h("p", Object.assign({}, props, {
      ref: ref, id: found.formMessageId, "data-slot": "form-message", className: lib.cn("cui-form-message", props.className)
    }), body);
  });

  lib.define("form", {
    Form: RHF.FormProvider, FormField: FormField, FormItem: FormItem, FormLabel: FormLabel, FormControl: FormControl,
    FormDescription: FormDescription, FormMessage: FormMessage, useFormField: useFormField
  });
})(window.CarlEgidUI.lib);
