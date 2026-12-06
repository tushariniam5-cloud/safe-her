from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge

from app.authentication.csrf import generate_csrf_token, validate_csrf_token
from app.authentication.decorators import login_required
from app.authentication.rate_limit import (
    is_blocked,
    record_failure,
    record_success,
    seconds_until_unblocked,
)
from app.services.authentication import (
    AuthenticationError,
    RegistrationError,
    authenticate_user,
    change_password,
    register_user,
)
from app.services.contacts import (
    ContactValidationError,
    add_contact,
    get_user_contact,
    list_user_contacts,
    remove_contact,
    update_contact,
)
from app.services.cybersecurity import (
    CybersecurityInputError,
    MAX_MESSAGE_LENGTH,
    MAX_URL_LENGTH,
    analyze_message,
    analyze_url,
)
from app.services.emergency_events import list_user_emergency_history
from app.services.fall_assistance import (
    FallAssistanceConflictError,
    FallAssistanceValidationError,
    list_user_history as list_fall_assistance_history,
    record_confirmation as record_fall_assistance_confirmation,
)
from app.services.location import (
    LocationValidationError,
    clear_last_known_location,
    get_saved_location,
    save_last_known_location,
    save_user_landmark,
)
from app.services.profile import ProfileError, get_profile, update_profile
from app.web import web


@web.context_processor
def inject_csrf_token():
    return {"csrf_token": generate_csrf_token}


@web.get("/")
def index():
    """Root route. Redirect authenticated users to the dashboard, others to login."""
    if session.get("user_id"):
        return redirect(url_for("web.dashboard"))
    return redirect(url_for("web.login"))


@web.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            flash("Your form expired. Please try again.", "error")
            return render_template("auth/register.html"), 400

        full_name = request.form.get("full_name", "")
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        try:
            register_user(full_name, email, password, confirm_password)
        except RegistrationError as error:
            flash(str(error), "error")
            return render_template(
                "auth/register.html",
                full_name=full_name.strip(),
                email=email.strip(),
            ), 400

        flash("Your account is ready. Please log in.", "success")
        return redirect(url_for("web.login"))

    return render_template("auth/register.html")


@web.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            flash("Your form expired. Please try again.", "error")
            return render_template("auth/login.html"), 400

        client_ip = request.remote_addr or "unknown"

        if is_blocked(client_ip):
            wait = seconds_until_unblocked(client_ip)
            flash(
                f"Too many failed login attempts. Please wait {wait // 60} minute(s) "
                "before trying again.",
                "error",
            )
            return render_template("auth/login.html"), 429

        email = request.form.get("email", "")
        password = request.form.get("password", "")

        try:
            user = authenticate_user(email, password)
        except AuthenticationError as error:
            record_failure(client_ip)
            flash(str(error), "error")
            return render_template("auth/login.html", email=email.strip()), 401

        record_success(client_ip)
        session.clear()
        session["user_id"] = user["id"]
        session.permanent = True
        flash("You are signed in.", "success")
        return redirect(url_for("web.dashboard"))

    return render_template("auth/login.html")


@web.get("/dashboard")
@login_required
def dashboard():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    contacts = list_user_contacts(user["id"])
    return render_template(
        "dashboard.html",
        user=user,
        contact_count=len(contacts),
        emergency_history=list_user_emergency_history(user["id"]),
    )


@web.get("/guidelines")
@login_required
def guidelines():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    return render_template("guidelines.html", user=user)


@web.get("/voice-sos")
@login_required
def voice_sos():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    return render_template("voice_sos.html", user=user)


@web.get("/fall-assistance")
@login_required
def fall_assistance():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    response = make_response(
        render_template(
            "fall_assistance.html",
            user=user,
            fall_assistance_history=list_fall_assistance_history(user["id"]),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@web.post("/fall-assistance/confirm")
@login_required
def confirm_fall_assistance():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        return jsonify({"error": "Please log in to continue."}), 401
    if not validate_csrf_token(request.headers.get("X-CSRF-Token", "")):
        return jsonify({"error": "Your session expired. Refresh and try again."}), 400

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "A confirmation request is required."}), 400
    try:
        record, created = record_fall_assistance_confirmation(
            user["id"],
            payload.get("confirmation_key"),
            payload.get("trigger_type"),
        )
    except FallAssistanceValidationError as error:
        return jsonify({"error": str(error)}), 400
    except FallAssistanceConflictError as error:
        return jsonify({"error": str(error)}), 409

    response_status = 201 if created else 200
    response = make_response(
        jsonify({**record, "created": created}), response_status
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _render_cybersecurity_page(
    user,
    message_text="",
    url_text="",
    message_result=None,
    url_result=None,
    form_error=None,
    status=200,
):
    response = make_response(
        render_template(
            "cybersecurity.html",
            user=user,
            message_text=message_text,
            url_text=url_text,
            message_result=message_result,
            url_result=url_result,
            form_error=form_error,
            max_message_length=MAX_MESSAGE_LENGTH,
            max_url_length=MAX_URL_LENGTH,
        ),
        status,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@web.route("/cybersecurity", methods=["GET", "POST"])
@login_required
def cybersecurity_assistance():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))

    message_text = ""
    url_text = ""
    message_result = None
    url_result = None
    form_error = None
    response_status = 200

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            form_error = "Your form expired. Please try again."
            response_status = 400
        else:
            analysis_type = request.form.get("analysis_type", "")
            try:
                if analysis_type == "message":
                    submitted_message = request.form.get("message_text", "")
                    if len(submitted_message) <= MAX_MESSAGE_LENGTH:
                        message_text = submitted_message
                    message_result = analyze_message(submitted_message)
                elif analysis_type == "url":
                    submitted_url = request.form.get("url_text", "")
                    if len(submitted_url) <= MAX_URL_LENGTH:
                        url_text = submitted_url
                    url_result = analyze_url(submitted_url)
                else:
                    raise CybersecurityInputError(
                        "Choose a message or URL analysis form."
                    )
            except CybersecurityInputError as error:
                form_error = str(error)
                response_status = 400

    return _render_cybersecurity_page(
        user,
        message_text=message_text,
        url_text=url_text,
        message_result=message_result,
        url_result=url_result,
        form_error=form_error,
        status=response_status,
    )


def _render_location_page(user):
    return render_template(
        "location.html",
        user=user,
        saved_location=get_saved_location(user["id"]),
    )


@web.get("/location")
@login_required
def location_assistant():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    return _render_location_page(user)


@web.post("/location/save")
@login_required
def save_location():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return _render_location_page(user), 400

    try:
        save_last_known_location(
            user["id"],
            request.form.get("latitude"),
            request.form.get("longitude"),
            request.form.get("accuracy_m"),
            request.form.get("captured_at"),
        )
    except LocationValidationError as error:
        flash(str(error), "error")
        return _render_location_page(user), 400

    flash("Last-known location saved. It is not a live location.", "success")
    return redirect(url_for("web.location_assistant"))


@web.post("/location/clear")
@login_required
def clear_location():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return _render_location_page(user), 400

    if clear_last_known_location(user["id"]):
        flash("Saved coordinates cleared. Your landmark was kept.", "success")
    else:
        flash("There was no saved coordinate location to clear.", "error")
    return redirect(url_for("web.location_assistant"))


@web.post("/location/landmark")
@login_required
def save_landmark():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return _render_location_page(user), 400

    landmark = request.form.get("landmark", "")
    try:
        save_user_landmark(user["id"], landmark)
    except LocationValidationError as error:
        flash(str(error), "error")
        return _render_location_page(user), 400

    if landmark.strip():
        flash("Your user-entered landmark was saved.", "success")
    else:
        flash("Your user-entered landmark was cleared.", "success")
    return redirect(url_for("web.location_assistant"))


@web.route("/contacts", methods=["GET", "POST"])
@login_required
def emergency_contacts():
    user_id = session["user_id"]
    user = get_profile(user_id)
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    form_data = {}

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            flash("Your form expired. Please try again.", "error")
            return render_template(
                "contacts/index.html",
                user=user,
                contacts=list_user_contacts(user_id),
                form_data=form_data,
            ), 400

        form_data = {
            "full_name": request.form.get("full_name", ""),
            "phone_number": request.form.get("phone_number", ""),
            "relationship": request.form.get("relationship", ""),
            "sms_consent": request.form.get("sms_consent") == "on",
        }
        try:
            add_contact(
                user_id,
                form_data["full_name"],
                form_data["phone_number"],
                form_data["relationship"],
                form_data["sms_consent"],
            )
        except ContactValidationError as error:
            flash(str(error), "error")
            return render_template(
                "contacts/index.html",
                user=user,
                contacts=list_user_contacts(user_id),
                form_data=form_data,
            ), 400

        flash("Emergency contact added.", "success")
        return redirect(url_for("web.emergency_contacts"))

    return render_template(
        "contacts/index.html",
        user=user,
        contacts=list_user_contacts(user_id),
        form_data=form_data,
    )


@web.route("/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
@login_required
def edit_contact(contact_id):
    user_id = session["user_id"]
    user = get_profile(user_id)
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    contact = get_user_contact(user_id, contact_id)
    if contact is None:
        abort(404)

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            flash("Your form expired. Please try again.", "error")
            return render_template(
                "contacts/edit.html", user=user, contact=contact
            ), 400

        form_data = {
            "id": contact_id,
            "full_name": request.form.get("full_name", ""),
            "phone_number": request.form.get("phone_number", "").strip(),
            "relationship": request.form.get("relationship", ""),
            "sms_consent": request.form.get("sms_consent") == "on",
        }
        try:
            updated_contact = update_contact(
                user_id,
                contact_id,
                form_data["full_name"],
                form_data["phone_number"] or contact["phone_number"],
                form_data["relationship"],
                form_data["sms_consent"],
            )
        except ContactValidationError as error:
            flash(str(error), "error")
            return render_template(
                "contacts/edit.html", user=user, contact=form_data
            ), 400

        if updated_contact is None:
            abort(404)
        if updated_contact["phone_number"] != contact["phone_number"]:
            flash(
                "Emergency contact updated. The changed number needs renewed "
                "SMS consent and verification before live SMS can be sent.",
                "success",
            )
        else:
            flash("Emergency contact updated.", "success")
        return redirect(url_for("web.emergency_contacts"))

    return render_template("contacts/edit.html", user=user, contact=contact)


@web.post("/contacts/<int:contact_id>/delete")
@login_required
def delete_contact(contact_id):
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return redirect(url_for("web.emergency_contacts")), 400
    if not remove_contact(session["user_id"], contact_id):
        abort(404)

    flash("Emergency contact deleted.", "success")
    return redirect(url_for("web.emergency_contacts"))


@web.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token", "")):
            flash("Your form expired. Please try again.", "error")
            return render_template("profile.html", user=user), 400

        try:
            user = update_profile(
                user["id"],
                request.form.get("full_name", ""),
                request.form.get("phone_number", ""),
                request.form.get("city", ""),
                request.files.get("profile_picture"),
            )
        except ProfileError as error:
            flash(str(error), "error")
            return render_template("profile.html", user=user), 400

        flash("Your profile has been updated.", "success")
        return redirect(url_for("web.profile"))

    return render_template("profile.html", user=user)


@web.post("/profile/password")
@login_required
def profile_password():
    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        flash("Please log in to continue.", "error")
        return redirect(url_for("web.login"))
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return render_template("profile.html", user=user), 400

    try:
        change_password(
            user["id"],
            request.form.get("current_password", ""),
            request.form.get("new_password", ""),
            request.form.get("confirm_password", ""),
        )
    except AuthenticationError as error:
        flash(str(error), "error")
        return redirect(url_for("web.profile"))

    flash("Your password has been changed.", "success")
    return redirect(url_for("web.profile"))


@web.get("/profile/picture")
@login_required
def profile_picture():
    user = get_profile(session["user_id"])
    if user is None or not user["profile_picture"]:
        abort(404)

    response = send_from_directory(
        current_app.config["PROFILE_PICTURE_FOLDER"],
        user["profile_picture"],
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@web.app_errorhandler(RequestEntityTooLarge)
def handle_large_request(error):
    if request.endpoint != "web.profile" or not session.get("user_id"):
        return "Request is too large.", 413

    user = get_profile(session["user_id"])
    if user is None:
        session.clear()
        return redirect(url_for("web.login"))

    flash("Profile pictures must be 3 MB or smaller.", "error")
    return render_template("profile.html", user=user), 413


@web.post("/logout")
@login_required
def logout():
    if not validate_csrf_token(request.form.get("csrf_token", "")):
        flash("Your form expired. Please try again.", "error")
        return render_template("auth/login.html"), 400

    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("web.login"))
