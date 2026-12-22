# Kanartic pour Home Assistant

Pilote les thermopompes Kanartic équipées d'un dongle Kanartic, directement sur le réseau
local : aucun compte, aucun mot de passe, aucun passage par Internet.

Chaque thermopompe apparaît avec un thermostat (mode, consigne, ventilation, volets,
préréglages), ses températures, la fréquence du compresseur, une puissance estimée et un
capteur de défaut.

Installation : ajouter ce dépôt au Marketplace (type Intégration), redémarrer, puis ajouter
« Kanartic » dans Paramètres > Appareils et services. Les dongles sont cherchés
automatiquement ; une adresse IP peut aussi être saisie.

La puissance est calculée : tension × courant de l'unité extérieure × 0,95, plus 30 W de
ventilateur. Le courant est donné par l'appareil en ampères entiers, donc à environ 115 W près.
Ce n'est pas une mesure de compteur, et l'échelle n'a pas été vérifiée à la pince ampèremétrique.
