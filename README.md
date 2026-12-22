# Kanartic pour Home Assistant

Pilote les thermopompes Kanartic équipées d'un dongle Kanartic, directement sur le réseau
local : aucun compte, aucun mot de passe, aucun passage par Internet.

Chaque thermopompe apparaît avec un thermostat (mode, consigne, ventilation, volets,
préréglages), ses températures, la fréquence du compresseur, une puissance estimée et un
capteur de défaut.

Installation : ajouter ce dépôt au Marketplace (type Intégration), redémarrer, puis ajouter
« Kanartic » dans Paramètres > Appareils et services. Les dongles sont cherchés
automatiquement ; une adresse IP peut aussi être saisie.

Les réglages propres à chaque modèle (volets par position, souffle, limite de puissance, iECO,
silence extérieur, nettoyage de l'échangeur, etc.) n'apparaissent que si la thermopompe déclare
les connaître. Ils passent par la commande `rawtx` du dongle, d'après les travaux de msmart-ng.

Follow Me fait régler la thermopompe sur une température mesurée ailleurs. Choisir n'importe
quelle sonde ou n'importe quel thermostat de la maison dans « Sonde Follow Me », puis activer
l'interrupteur « Follow Me ». La mesure est envoyée quand elle change et au moins toutes les
5 minutes. Si la sonde ne répond plus pendant 15 minutes, la thermopompe reprend sa propre sonde,
puis revient à la sonde choisie dès qu'elle répond. L'action « Donner la température de la pièce »
envoie une valeur à la main, valable 15 minutes. L'action « Lire ou essayer un réglage » sert aux essais.

La puissance vient de la mesure de l'unité extérieure quand elle en a une. Sinon elle est calculée : tension × courant de l'unité extérieure × 0,95, plus 30 W de
ventilateur. Le courant est donné par l'appareil en ampères entiers, donc à environ 115 W près.
Ce n'est pas une mesure de compteur, et l'échelle n'a pas été vérifiée à la pince ampèremétrique.
