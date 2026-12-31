import pytest

from app.integrations.providers import PROVIDER_CONFIGS, public_provider_catalogue, validate_provider_configuration


def valid_razorpay_configuration():
    return {
        "provider_code": "razorpay",
        "capability": "payment",
        "environment": "TEST",
        "public_configuration": {"key_id": "rzp_test_identifier"},
        "secrets": {"key_secret": "not-returned", "webhook_secret": "not-returned"},
    }


def test_catalogue_contains_only_enabled_registered_providers_and_no_secret_values():
    catalogue = public_provider_catalogue()
    assert [(item["capability"], item["provider_code"], item["display_name"]) for item in catalogue] == [
        ("communication", "twilio", "Twilio"),
        ("communication", "msg91", "MSG91"),
        ("payment", "razorpay", "Razorpay"),
        ("payment", "razorpay_pharmacy", "Razorpay, pharmacy account"),   # HMS-R044
        ("payment", "razorpay_lab", "Razorpay, lab account"),
        ("document_storage", "cloudinary", "Cloudinary"),
    ]
    assert all(field["write_only"] and "value" not in field for item in catalogue for field in item["secret_fields"])
    by_provider = {item["provider_code"]: item for item in catalogue}
    assert by_provider["twilio"]["supported_channels"] == ["SMS", "WHATSAPP"]
    assert by_provider["msg91"]["supported_channels"] == ["SMS", "WHATSAPP"]  # WhatsApp since A-05
    assert by_provider["msg91"]["secret_fields"][0]["field_code"] == "auth_key"
    assert all(field["field_code"] != "auth_key" for field in by_provider["msg91"]["public_fields"])


@pytest.mark.parametrize("change, message", [
    ({"provider_code": "custom_vendor"}, "Unsupported provider"),
    ({"capability": "communication"}, "capability"),
    ({"environment": "SANDBOX"}, "environment"),
    ({"public_configuration": {}}, "key_id"),
    ({"public_configuration": {"key_id": "id", "key_secret": "leak"}}, "Unknown or secret"),
    ({"public_configuration": {"key_id": "id", "unexpected": "value"}}, "Unknown or secret"),
])
def test_provider_contract_rejects_invalid_tenant_selection(change, message):
    payload = valid_razorpay_configuration()
    payload.update(change)
    with pytest.raises(ValueError, match=message):
        validate_provider_configuration(**payload)


def test_disabled_provider_cannot_be_selected(monkeypatch):
    config = PROVIDER_CONFIGS["razorpay"]
    monkeypatch.setitem(PROVIDER_CONFIGS, "razorpay", type(config)(**{**config.__dict__, "enabled_for_tenant_selection": False}))
    with pytest.raises(ValueError, match="not enabled"):
        validate_provider_configuration(**valid_razorpay_configuration())


def test_valid_msg91_configuration_needs_only_the_auth_key():
    # Template ids moved to Message Templates; the connection holds account details only.
    config = validate_provider_configuration(
        provider_code="msg91",
        capability="communication",
        environment="TEST",
        public_configuration={},
        secrets={"auth_key": "secret-auth-key"},
    )
    assert config.supported_channels == ("SMS", "WHATSAPP")


def test_msg91_configuration_rejects_missing_auth_key():
    with pytest.raises(ValueError, match="auth_key"):
        validate_provider_configuration(
            provider_code="msg91",
            capability="communication",
            environment="TEST",
            public_configuration={},
            secrets={},
        )


def test_connections_hold_no_template_ids_and_explain_their_fields():
    by_provider = {item["provider_code"]: item for item in public_provider_catalogue()}
    msg91_fields = [field["field_code"] for field in by_provider["msg91"]["public_fields"]]
    twilio_fields = [field["field_code"] for field in by_provider["twilio"]["public_fields"]]
    assert msg91_fields == ["whatsapp_integrated_number"]
    assert "region" not in twilio_fields and "whatsapp_sender" in twilio_fields
    twilio_secrets = {field["field_code"]: field for field in by_provider["twilio"]["secret_fields"]}
    assert "replies" in twilio_secrets["auth_token"]["help"]
    assert all("help" in field for item in by_provider.values() for field in item["public_fields"] + item["secret_fields"])


@pytest.mark.parametrize("provider, legacy", [
    ("msg91", {"otp_template_id": "old-otp", "sms_template_id": "old-flow"}),
    ("twilio", {"region": "us1"}),
])
def test_retired_fields_are_still_accepted_on_existing_connections(provider, legacy):
    secrets = {"auth_key": "k"} if provider == "msg91" else {"api_key_secret": "s"}
    public = {} if provider == "msg91" else {"account_sid": "AC1", "api_key_sid": "SK1"}
    validate_provider_configuration(provider_code=provider, capability="communication", environment="TEST",
                                    public_configuration={**public, **legacy}, secrets=secrets)
