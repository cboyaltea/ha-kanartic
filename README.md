# Kanartic pour Home Assistant

Pilote les thermopompes Kanartic équipées d'un dongle Kanartic, directement sur le réseau
local : aucun compte, aucun mot de passe, aucun passage par Internet.

Chaque thermopompe apparaît avec un thermostat (mode, consigne, ventilation, volets,
préréglages), ses températures, la fréquence du compresseur, une puissance estimée et un
capteur de défaut.

Installation : ajouter ce dépôt au Marketplace (type Intégration), redémarrer, puis ajouter
« Kanartic » dans Paramètres > Appareils et services. Les dongles sont cherchés
automatiquement ; une adresse IP peut aussi être saisie.

La puissance est une estimation du dongle, pas une mesure de compteur. Elle reste
inconnue tant que le dongle n'a pas de point de départ fiable, c'est-à-dire un courant relevé
compresseur arrêté et inférieur au courant en marche.
