# Admin user profile for ISO and netboot installer images (no sops at install time)
{
  settings,
  ...
}:

{
  users.users.${settings.adminUser} = {
    isNormalUser = true;
    extraGroups = [ "wheel" ];
    password = settings.setupPassword;
    openssh.authorizedKeys.keys = settings.sshPubKeys;
  };

  security.sudo.wheelNeedsPassword = false;
}
