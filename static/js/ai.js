// "Fill from ad" waits for Gemini (the user needs the filled form), which takes a few
// seconds, sometimes longer. Disable the button and say so; this also stops double submissions.
// Everything else the AI does runs in the background (services/ai_jobs.py).
document.querySelectorAll("form[data-ai-run]").forEach((form) => {
    form.addEventListener("submit", () => {
        const button = form.querySelector("button[type=submit]");
        if (!button) return;
        button.disabled = true;
        button.textContent = "Working… this can take up to a minute";
    });
});

// CV field: show the chosen file's name in place of the hint.
document.querySelectorAll("label.ai-file").forEach((field) => {
    const input = field.querySelector("input[type=file]");
    const name = field.querySelector("[data-file-name]");
    const hint = name.textContent;
    input.addEventListener("change", () => {
        const file = input.files[0];
        name.textContent = file ? file.name : hint;
        name.classList.toggle("is-chosen", Boolean(file));
    });
});
