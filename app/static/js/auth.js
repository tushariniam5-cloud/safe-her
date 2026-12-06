const registrationForm = document.querySelector("#register-form");

if (registrationForm) {
    const password = registrationForm.querySelector("#password");
    const confirmation = registrationForm.querySelector("#confirm_password");

    function validatePasswordConfirmation() {
        confirmation.setCustomValidity(
            confirmation.value && confirmation.value !== password.value
                ? "The passwords do not match."
                : ""
        );
    }

    password.addEventListener("input", validatePasswordConfirmation);
    confirmation.addEventListener("input", validatePasswordConfirmation);
}
