# License notice

GC Bridge is based on **Hiddify** (https://github.com/hiddify/hiddify-app),
commit `397221b5ced7571f168b0337a879d485fcc1009b`, which is licensed under
the **GNU General Public License v3.0** (see `upstream-hiddify/LICENSE.md`).

Obligations when distributing the GC Bridge APK to customers:

1. Offer the complete corresponding source code of the fork under GPL-3.0
   (e.g. a public GitHub fork linked from the app's About screen).
2. Keep all upstream copyright and license notices intact.
3. Mark the app as modified (GC Bridge branding + activation feature) and do
   not imply endorsement by the Hiddify project.
4. The hiddify-core / sing-box native libraries keep their own licenses;
   include their notices as upstream does.

The activation backend in `backend/` and the activation screen/client in
`app-patch/` are original code written for GC IT Solutions. Once the
activation code is compiled into the distributed app, it becomes part of
the GPL-3.0 work.
