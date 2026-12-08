# Y-Food × Y-Transit

## README 4 --- Gestion des livraisons et intégration opérationnelle

**Version :** 1.0 --- Spécification d'intégration initiale\
**Systèmes :** Y-Food et Y-Transit\
**Responsabilité de la livraison :** Y-Transit\
**Responsabilité de la commande alimentaire :** Y-Food

------------------------------------------------------------------------

# 1. Objet du document

Ce document définit la frontière fonctionnelle entre Y-Food et Y-Transit
pour les commandes alimentaires nécessitant une livraison extérieure.

Y-Food gère l'établissement, les articles, la disponibilité, la
commande, la préparation et la remise de la commande au service de
livraison.

Y-Transit gère la mission de livraison : recherche des livreurs,
sélection du meilleur livreur disponible selon ses règles métier,
affectation, collecte, transport, remise au client, suivi et gestion des
incidents de livraison.

Y-Food ne doit pas reproduire le moteur de sélection des livreurs de
Y-Transit.

# 2. Principes de séparation

1.  Une commande alimentaire appartient à Y-Food.
2.  Une mission de livraison appartient à Y-Transit.
3.  Y-Food décide si une commande peut être acceptée et préparée.
4.  Y-Food détermine le moment où la commande est prête à être remise au
    livreur.
5.  Y-Transit décide quel livreur effectuerа la mission, selon son
    système de sélection.
6.  Y-Transit gère le suivi de la mission jusqu'à la livraison ou à sa
    clôture avec incident.
7.  Les deux systèmes échangent des identifiants stables et des
    événements authentifiés.
8.  Les répétitions réseau ne doivent jamais créer plusieurs missions
    pour une même demande logique.

# 3. Moment de création de la demande de livraison

Le parcours nominal prévu est :

1.  Le client choisit la livraison extérieure sur Y-Food.
2.  La commande est reçue par l'établissement.
3.  Le caissier vérifie la disponibilité des plats ou produits.
4.  La commande est confirmée.
5.  La cuisine reçoit la commande et la prépare.
6.  Le cuisinier valide la fin de préparation.
7.  Y-Food transmet la demande de livraison à Y-Transit.
8.  Y-Transit recherche et sélectionne le meilleur livreur disponible.
9.  Le livreur se rend au point de collecte.
10. La commande est remise au livreur.
11. Le livreur effectue la livraison.
12. Y-Transit confirme le résultat à Y-Food.

Le déclenchement exact de la recherche du livreur devra être défini avec
Y-Transit. Le scénario initial ci-dessus déclenche la demande après
préparation. Une évolution pourrait permettre une pré-affectation avant
la fin de la préparation afin de réduire l'attente, sans transférer la
commande au livreur avant qu'elle soit prête.

# 4. Informations transmises par Y-Food

Y-Food doit transmettre uniquement les informations nécessaires à
l'exécution de la mission.

## 4.1 Références

-   Identifiant unique de commande Y-Food.
-   Identifiant de l'établissement.
-   Identifiant de la demande de livraison.
-   Clé d'idempotence.
-   Date et heure de création.
-   Référence de corrélation entre les systèmes.

## 4.2 Point de collecte

-   Nom de l'établissement.
-   Adresse ou coordonnées du point de collecte.
-   Instructions d'accès.
-   Contact opérationnel autorisé.
-   Horaires ou fenêtre de collecte.
-   Informations utiles pour identifier la commande.

## 4.3 Destination

-   Adresse ou coordonnées du client.
-   Instructions de livraison.
-   Nom et moyen de contact du destinataire, selon les règles de
    confidentialité.
-   Fenêtre de livraison souhaitée, si applicable.

## 4.4 Informations sur le colis

-   Nombre de sacs ou colis.
-   Description logistique utile.
-   Fragilité ou précautions de transport déclarées.
-   Besoin particulier de maintien ou de manipulation, uniquement si
    Y-Transit prend en charge ce type de contrainte.
-   Montant à collecter à destination, seulement si un paiement à la
    livraison est prévu et accepté par les deux systèmes.

Y-Food ne doit pas transmettre inutilement les détails privés de la
commande alimentaire au livreur. Le niveau de détail visible par le
livreur doit être limité aux besoins logistiques.

## 4.5 Demande asynchrone et panier multi-restaurants (refonte v2)

-   La demande est **enregistrée** quand la cuisine a terminé ; le client voit « Livraison en cours de
    traitement ». Le worker la transmet à Y-Transit (clé d'idempotence `yfood-<panier ou commande>`, aucune
    recréation en cas de réponse perdue) ; le client voit ensuite « en cours » quand un livreur accepte, puis
    « livrée ».
-   Un panier de plusieurs restaurants donne **une seule mission**, transmise quand tous les restaurants sont
    prêts (un restaurant retiré du panier ne bloque pas les autres). Le corps contient `pickups` : un point de
    collecte par restaurant (adresse, position, contact, code de remise, **plats : nom, photo, description,
    quantité**), et `dropoff` : adresse, **repère**, position de l'épingle, destinataire.
-   Le livreur voit tous les colis et tous les points de collecte et **accepte tout ou rien** (côté Y-Transit).
-   Tarif : `POST /deliveries/estimate` avec tous les points ; Y-Transit applique sa grille (forfait + prix au km
    de la tournée complète calculée par OSRM + supplément par arrêt supplémentaire, arrondi, minimum).
    Le prix est affiché au client avant paiement. Pas de négociation au lancement ; prime automatique payée par
    la plateforme si aucun livreur n'accepte (côté Y-Transit).
-   Les copies WhatsApp des notifications concernent aussi les livreurs (côté Y-Transit).

# 5. Sélection du meilleur livreur

La sélection du livreur est entièrement gérée par Y-Transit.

Y-Food transmet une mission et les contraintes logistiques. Y-Transit
évalue les livreurs disponibles avec son propre système métier, puis
affecte le livreur le plus approprié selon les critères et priorités
définis dans Y-Transit.

La notion de « meilleur livreur » doit être définie et calculée dans
Y-Transit. Elle peut dépendre des critères métier que ce projet retient,
par exemple la disponibilité, la proximité, la capacité à effectuer la
mission, la fiabilité et les règles de répartition entre livreurs. Cette
liste est indicative : le présent document ne fixe pas l'algorithme ni
ses pondérations.

Y-Food reçoit le résultat de l'affectation et les informations de suivi
autorisées. Il ne classe pas lui-même les livreurs et ne contourne pas
l'affectation de Y-Transit.

# 6. États de la mission de livraison

Les états exacts seront alignés sur le modèle définitif de Y-Transit.
Proposition de correspondance :

-   `requested` : demande reçue par Y-Transit.
-   `searching_courier` : recherche d'un livreur.
-   `courier_assigned` : livreur sélectionné.
-   `courier_arriving` : livreur en route vers le point de collecte.
-   `at_pickup` : livreur arrivé au point de collecte.
-   `picked_up` : commande récupérée.
-   `in_transit` : livraison en cours.
-   `at_destination` : livreur arrivé à destination.
-   `delivered` : remise confirmée.
-   `delivery_failed` : livraison échouée.
-   `cancelled` : mission annulée.
-   `incident` : incident nécessitant un traitement.

Ces libellés sont des propositions d'intégration, pas des états imposés
à Y-Transit. Le mapping officiel devra être documenté dans le contrat
API.

# 7. Remise de la commande au livreur

La fin de préparation dans Y-Food ne signifie pas que le livreur a
récupéré la commande.

Deux événements doivent rester distincts :

-   `preparation_completed` : la cuisine confirme que la commande est
    prête.
-   `picked_up` : Y-Transit confirme que le livreur a effectivement
    récupéré la commande.

Au moment de la collecte, une vérification peut associer : - Identifiant
de commande. - Identifiant de mission. - Identifiant du livreur. - Heure
de remise. - Employé ayant remis la commande. - Confirmation de
collecte.

Une preuve de remise peut être ajoutée selon les capacités et les règles
de Y-Transit.

# 8. Notifications et synchronisation

## 8.1 Notifications vers Y-Food

Y-Transit peut transmettre les événements utiles : - Demande acceptée. -
Recherche en cours. - Livreur affecté. - Livreur arrivé au point de
collecte. - Commande collectée. - Livraison en cours. - Livraison
terminée. - Livraison échouée. - Incident ou annulation.

Y-Food utilise ces événements pour mettre à jour l'écran de commande et
informer l'établissement et le client.

## 8.2 Notifications vers le livreur

Les notifications destinées au livreur relèvent de Y-Transit. Y-Food ne
doit pas envoyer directement au livreur des instructions qui contournent
la mission officielle.

## 8.3 Notifications vers le client

Y-Food peut afficher une vue unifiée de la commande et de la livraison,
à partir des informations transmises par Y-Transit. Les notifications
doivent éviter les doublons si les deux systèmes notifient le même
événement. Une politique de responsabilité des notifications doit être
convenue.

# 9. Contrat API et fiabilité

Le contrat technique doit préciser : - Endpoint de création de
mission. - Format et version du payload. - Authentification service à
service. - Clé d'idempotence. - Format des réponses. - Codes d'erreur. -
Webhooks ou mécanisme de remontée des états. - Signature et vérification
des événements. - Politique de retry. - Délais d'expiration. - Procédure
de réconciliation.

Aucun endpoint ni secret ne doit être inventé dans l'implémentation. Les
deux projets doivent valider ensemble le contrat avant de connecter les
environnements.

## 9.1 Idempotence

Une demande répétée avec la même clé d'idempotence doit renvoyer la
mission existante ou un résultat équivalent, sans créer une nouvelle
mission.

Y-Food doit conserver l'identifiant de mission retourné par Y-Transit.

## 9.2 Webhooks

Chaque événement entrant doit : - Être authentifié. - Être validé selon
le schéma attendu. - Être associé à une mission connue. - Être
dédupliqué. - Être enregistré. - Mettre à jour l'état local uniquement
si la transition est valide.

Un événement reçu en double ne doit pas répéter les effets métier.

## 9.3 Réconciliation

Si un webhook est perdu ou si une panne survient, Y-Food doit pouvoir
demander l'état courant d'une mission à Y-Transit, selon les capacités
de son API.

La réconciliation ne doit pas créer une nouvelle mission.

# 10. Annulations, incidents et cas particuliers

Les deux systèmes doivent définir les règles de responsabilité pour : -
Client qui annule avant la préparation. - Client qui annule après le
début de préparation. - Commande prête mais aucun livreur affecté. -
Livreur qui ne se présente pas. - Établissement qui ne remet pas la
commande. - Adresse incorrecte ou client injoignable. - Livraison
impossible. - Commande endommagée ou remise incomplète. - Paiement à la
livraison non encaissé, si ce mode existe. - Retour éventuel de la
commande.

Y-Food reste responsable des décisions portant sur la préparation et la
commande alimentaire. Y-Transit reste responsable de la mission et des
événements de livraison. Les conséquences financières doivent être
définies dans un accord commun et enregistrées dans les deux systèmes.

# 11. Paiement et flux financiers

Le prix des produits, les frais de livraison et les éventuels frais de
service doivent rester distincts.

Décisions (refonte v2) :

-   **Qui encaisse** : la plateforme, une seule fois pour tout le panier (plats + frais de service + livraison),
    via PayDunya.
-   **Confirmation** : notification serveur PayDunya vérifiée, puis relecture de la facture.
-   **Frais de livraison** : collectés par la plateforme, reversés à Y-Transit à la remise (moins la commission
    livraison, par défaut 100 F par panier), par reversements groupés vers `YTRANSIT_PAYOUT_ACCOUNT`.
-   **Remboursements** : automatiques pour la part d'une commande annulée avant validation par la caisse ou
    refusée ; la livraison est remboursée si tout le panier est annulé (mission annulée).
-   **Paiement à la livraison** : conservé pour les commandes d'un seul restaurant passées par l'ancien parcours ;
    le panier du nouveau front-end est toujours payé avant préparation.

Une confirmation de paiement ne doit pas être déduite d'une simple
redirection navigateur. Les notifications du prestataire de paiement ou
une vérification serveur fiable doivent faire foi.

# 12. Données personnelles et sécurité

-   Transmettre uniquement les données nécessaires à la livraison.
-   Ne pas exposer les informations privées de la commande au-delà du
    besoin opérationnel.
-   Authentifier les appels entre services.
-   Vérifier l'origine des webhooks.
-   Protéger les coordonnées du client.
-   Définir une durée de conservation des informations de livraison.
-   Journaliser les accès et les changements d'état.
-   Ne jamais inscrire les clés ou tokens dans les journaux.

# 13. Indicateurs partagés

Indicateurs possibles : - Temps entre demande et affectation. - Temps
d'arrivée au point de collecte. - Temps d'attente à l'établissement. -
Temps de trajet. - Taux de livraison réussie. - Taux d'incidents. - Taux
d'annulation. - Écart entre heure de préparation terminée et collecte. -
Écart entre délai estimé et délai réel.

Les indicateurs doivent conserver la provenance des données : temps de
préparation Y-Food, temps d'affectation Y-Transit, temps de livraison
Y-Transit.

# 14. Scénario nominal de bout en bout

1.  Le client passe commande sur la page d'un établissement Y-Food.
2.  La caisse reçoit la commande et vérifie la disponibilité.
3.  La caisse confirme la commande.
4.  La cuisine reçoit une notification.
5.  Le cuisinier prépare les articles et valide la fin de préparation.
6.  Y-Food transmet la demande de livraison à Y-Transit.
7.  Y-Transit accepte la demande et cherche un livreur.
8.  Y-Transit sélectionne le meilleur livreur disponible selon ses
    règles métier.
9.  Le livreur reçoit la mission dans Y-Transit.
10. Le livreur arrive au point de collecte.
11. L'établissement lui remet la commande.
12. Y-Transit confirme la collecte.
13. Le livreur effectue la livraison.
14. Y-Transit confirme la remise au destinataire.
15. Y-Food clôture le parcours de commande avec l'état de livraison
    confirmé.

# 15. Points à valider entre les deux projets

Avant développement de l'intégration, il faudra confirmer : - Le moment
exact de création et d'affectation de la mission. - Les champs
obligatoires du payload. - Les endpoints et versions API. - Le mécanisme
d'authentification. - Les événements et états officiels de Y-Transit. -
Les règles de collecte et de preuve de remise. - Les responsabilités de
notification. - Les règles d'annulation et d'incident. - Le modèle de
paiement et de rapprochement. - Les données du livreur visibles dans
Y-Food. - Les conditions de fonctionnement si aucun livreur n'est
disponible.

# 16. Conclusion

Y-Food et Y-Transit doivent fonctionner comme deux services spécialisés
et interconnectés. Y-Food garantit que la commande alimentaire est
valide, disponible et préparée. Y-Transit prend ensuite le relais pour
trouver le meilleur livreur selon son propre système, récupérer la
commande et la livrer au client.

Cette séparation permet à Y-Food de rester concentré sur les
établissements et les produits alimentaires, tout en profitant de
l'infrastructure métier de livraison de Y-Transit.
