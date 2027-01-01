import os


def build_swift_environment(client):
    """
    Return the environment for the Swift helper, which sends its own requests.

    AW_AUTHORIZATION is the Authorization header that aw-client sends to this
    server, if any. aw-client has no public accessor for it, and releases up to
    0.5.15 have neither attribute.
    """
    env = dict(os.environ)
    env.pop("AW_AUTHORIZATION", None)
    api_key = getattr(client, "server_api_key", None)
    authorization = (
        f"Bearer {api_key}" if api_key else getattr(client, "_basic_auth", None)
    )
    if authorization:
        env["AW_AUTHORIZATION"] = authorization
    return env


def build_swift_command(
    binpath,
    server_address,
    bucket_id,
    client_hostname,
    client_name,
    exclude_title=False,
    exclude_titles=None,
    exclude_apps=None,
    research_category_map=None,
    research_app_category_map=None,
):
    command = [binpath, server_address, bucket_id, client_hostname, client_name]
    if exclude_title:
        command.append("--exclude-title")
    for title in exclude_titles or []:
        command.extend(["--exclude-titles", title])
    for app in exclude_apps or []:
        command.extend(["--exclude-apps", app])
    if research_category_map is not None:
        command.append("--research")
        for pattern, category in research_category_map.items():
            command.extend(["--research-category", pattern, category])
        for app_name, category in (research_app_category_map or {}).items():
            command.extend(["--research-app-category", app_name, category])
    return command
