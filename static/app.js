/* CB Maintenance — Client JS */
document.addEventListener('DOMContentLoaded', function () {
  document.querySelectorAll('.filter-bar select').forEach(function (el) {
    el.addEventListener('change', function () { this.form.submit(); });
  });
});
