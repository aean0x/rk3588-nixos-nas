# Primary admin user module
{
  config,
  settings,
  ...
}:

{
  users.groups.media = { };

  users.users.${settings.adminUser} = {
    isNormalUser = true;
    hashedPasswordFile = config.sops.secrets.user_hashedPassword.path;
    description = settings.description;
    extraGroups = [
      "wheel"
      "video"
      "media"
    ];
    openssh.authorizedKeys.keys = settings.sshPubKeys;
  };

  security.sudo.wheelNeedsPassword = false;

  # Site git author (settings.nix). hermes-pnp adds credential.helper.
  # ISO sets programs.git.enable = false.
  programs.git = settings.programs.git or { };
}
