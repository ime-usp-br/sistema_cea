(function () {
    "use strict";

    function summaryIsVisible(summary) {
        if (!summary || summary.hidden) return false;
        var styles = window.getComputedStyle(summary);
        if (styles.display === "none" || styles.visibility === "hidden") return false;
        return summary.textContent.trim().length > 0;
    }

    function focusErrorSummary() {
        var summary = document.getElementById("form-error-summary");
        if (!summaryIsVisible(summary)) return;
        summary.focus();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", focusErrorSummary);
    } else {
        focusErrorSummary();
    }
})();
