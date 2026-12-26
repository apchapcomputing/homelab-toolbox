# Desktop (GNOME, VS Code, Blender)

GNOME on Wayland starts at boot. The role is `roles/desktop`. Run it from your PC:

```
ansible-galaxy collection install -r requirements.yml
ansible-playbook site.yml --tags desktop
```

Then reboot the laptop once. It boots to the GDM login screen. Log in as the admin user.

## Sitting at the laptop (`desktop_mode: local`)

Nothing else to do. Closing the lid still does not suspend it (the `base` role ignores the lid switch).
Blender runs from the app grid, or `flatpak run org.blender.Blender`. VS Code is `code`.
Blender uses the Intel GPU. The NVIDIA MX150 is left alone on purpose.

## Back to remote use, lid closed (`desktop_mode: remote`)

1. Set `desktop_mode: remote` in `group_vars/all.yml` and run the role again. It starts `gnome-remote-desktop`.
2. Once, on the Dell, create a certificate and a login for RDP. The password is not kept in this repo.

   ```
   sudo openssl req -new -newkey rsa:4096 -days 3650 -nodes -x509 \
     -subj "/CN=rhel10-dell" -keyout /etc/gnome-remote-desktop/rdp.key -out /etc/gnome-remote-desktop/rdp.crt
   sudo grdctl --system rdp set-tls-key /etc/gnome-remote-desktop/rdp.key
   sudo grdctl --system rdp set-tls-cert /etc/gnome-remote-desktop/rdp.crt
   sudo grdctl --system rdp set-credentials <rdp-user>
   sudo grdctl --system rdp enable
   ```

3. From your PC, connect an RDP client to `rhel10-dell:3389` over Tailscale.

RDP is never opened on the LAN. Only `tailscale0` (the trusted zone) can reach it.
Check with `sudo firewall-cmd --list-all`: no `rdp` or `3389` outside the trusted zone.

## Settings

- `desktop_autologin: true` skips the login screen. Anyone who opens the lid gets the session.
- `desktop_install_vscode` and `desktop_install_blender` turn each app off.

## Not tested

The role was written without running Ansible or `dnf` against the Dell. First run it with `--check`.
If `@Server with GUI` is not the group name on RHEL 10.2, `dnf group list` shows the right one.
