/* Label print page: the Print button, and showing the custom size fields. */
var printButton = document.getElementById("print-labels");
if (printButton) printButton.addEventListener("click", function () { window.print(); });

var size = document.getElementById("size");
var custom = document.querySelector(".custom-size");
if (size && custom) {
  size.addEventListener("change", function () {
    custom.hidden = size.value !== "custom";
    if (size.value !== "custom") size.form.submit();
  });
}
