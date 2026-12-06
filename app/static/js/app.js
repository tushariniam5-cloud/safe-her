const profilePictureInput = document.querySelector("[data-profile-picture]");

if (profilePictureInput) {
    profilePictureInput.addEventListener("change", () => {
        const file = profilePictureInput.files[0];
        if (!file) {
            return;
        }

        const preview = document.querySelector("[data-profile-preview]");
        const initial = document.querySelector("[data-profile-initial]");
        const previousUrl = preview.dataset.objectUrl;
        if (previousUrl) {
            URL.revokeObjectURL(previousUrl);
        }

        const imageUrl = URL.createObjectURL(file);
        preview.src = imageUrl;
        preview.dataset.objectUrl = imageUrl;
        preview.hidden = false;
        if (initial) {
            initial.hidden = true;
        }
    });
}

document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
        if (!window.confirm(form.dataset.confirm)) {
            event.preventDefault();
        }
    });
});
