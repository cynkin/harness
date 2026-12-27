fn main() {
    // The cuse icon and a description, so the UAC prompt shows cuse's logo.
    embed_resource::compile("confirm.rc", embed_resource::NONE).manifest_optional().unwrap();
}
