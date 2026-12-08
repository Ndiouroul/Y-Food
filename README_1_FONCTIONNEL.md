# Y-Food

## README 1 --- Spécifications fonctionnelles et règles métier

**Version :** 1.0 --- Base fonctionnelle initiale\
**Projet :** Y-Food\
**Nature :** Plateforme spécialisée dans les activités alimentaires\
**Documents associés :** README opérationnel, README technique, README
intégration Y-Transit

------------------------------------------------------------------------

# 1. Vision et périmètre

Y-Food est une plateforme destinée aux restaurants et à toutes les
structures dont l'activité porte sur les produits alimentaires, qu'il
s'agisse de préparer des repas, de vendre des aliments bruts, de
transformer des denrées ou de fournir des produits alimentaires à
d'autres professionnels.

Y-Food reprend les principes de plateforme de Y-Shops, mais son
catalogue, ses contrôles et ses processus sont spécialisés dans le
domaine alimentaire.

La plateforme doit notamment prendre en charge :

-   Les restaurants, fast-foods, gargotes, cafés, boulangeries,
    pâtisseries et traiteurs.
-   Les cantines, hôtels et établissements proposant des repas.
-   Les commerces alimentaires vendant des produits emballés ou non
    transformés.
-   Les détaillants, grossistes et fournisseurs exclusivement
    alimentaires.
-   Les producteurs et transformateurs alimentaires, selon les
    catégories d'activité autorisées.

Y-Food ne doit pas être considéré comme une simple version de Y-Shops
avec une catégorie « Restaurant ». Les données et les opérations doivent
représenter les contraintes propres à l'alimentation : disponibilité
quotidienne, horaires de service, quantités, préparation,
personnalisation, conservation, rupture, retrait et livraison.

## 1.1 Principes fondamentaux

1.  Toute structure inscrite comme vendeur sur Y-Food doit exercer une
    activité alimentaire autorisée.

2.  Tout article publié doit être un produit alimentaire ou une offre
    directement liée à une prestation alimentaire autorisée.

3.  Les photographies, le nom, la catégorie et la description d'un
    article doivent être cohérents entre eux.

4.  Chaque établissement dispose d'une page dédiée présentant son
    activité et son offre actuellement disponible.

5.  Un établissement peut publier un menu du jour, une carte permanente,
    ou les deux.

6.  La disponibilité doit pouvoir être modifiée sans supprimer
    l'article.

7.  

    Une commande ne devient pas automatiquement une commande à préparer
    :   l'établissement doit d'abord confirmer les disponibilités.

8.  Les rôles et postes de travail sont configurables par le gérant.

9.  La livraison extérieure est confiée à Y-Transit, qui conserve la
    responsabilité de sa propre sélection et de son exécution.

10. Les événements importants doivent être historisés et les opérations
    financières doivent rester vérifiables.

# 2. Types de structures alimentaires

Chaque compte professionnel choisit un ou plusieurs types d'activité
compatibles avec son établissement.

Exemples de catégories :

-   Restaurant traditionnel.
-   Restaurant spécialisé.
-   Fast-food et restauration rapide.
-   Vente de plats à emporter.
-   Traiteur et événementiel.
-   Boulangerie et pâtisserie.
-   Café, salon de thé et boissons.
-   Cantine et restauration collective.
-   Hôtel proposant une offre alimentaire.
-   Épicerie et commerce alimentaire.
-   Boucherie et charcuterie.
-   Poissonnerie.
-   Primeur, fruits et légumes.
-   Commerce de céréales, riz, farine et légumineuses.
-   Grossiste et fournisseur de denrées alimentaires.
-   Producteur ou transformateur alimentaire.

La liste doit être administrable afin d'ajouter de nouvelles catégories
sans modifier toute l'application.

Un compte peut gérer plusieurs établissements ou plusieurs activités,
sous réserve des capacités de son abonnement et des règles de
validation.

# 3. Page publique dédiée à chaque établissement

Chaque établissement possède une page publique propre, accessible depuis
la recherche Y-Food, un lien direct ou un QR code.

La page présente au minimum :

-   Nom commercial et identité visuelle.
-   Type d'établissement.
-   Description et spécialités.
-   Adresse, localisation et zone desservie.
-   Horaires d'ouverture et horaires de service.
-   Moyens de contact autorisés.
-   Conditions de commande.
-   Modes de retrait et de consommation sur place.
-   Disponibilité de la livraison.
-   Menu du jour et/ou catalogue des produits disponibles.
-   Prix, photos et descriptions.
-   Informations utiles sur les ingrédients et options, lorsqu'elles
    sont fournies.
-   Statut actuel : ouvert, fermé, temporairement indisponible ou
    commandes suspendues.

La page doit distinguer clairement les horaires d'ouverture de
l'établissement, les horaires de prise de commande et les horaires de
disponibilité de chaque offre.

# 4. Menus, cartes et catalogue alimentaire

## 4.1 Deux modes de publication complémentaires

Un établissement peut utiliser :

**Menu du jour** - Offre valable pour une date ou une période
déterminée. - Plats et produits disponibles ce jour-là. - Prix et
quantités éventuellement limités. - Heure de début et de fin de
disponibilité. - Possibilité de marquer un plat épuisé sans le
supprimer.

**Carte ou catalogue permanent** - Produits proposés régulièrement. -
Catégories : entrées, plats, accompagnements, desserts, boissons,
produits bruts, épicerie, etc. - Disponibilité selon les jours, horaires
et stocks. - Variantes, formats et options lorsque cela s'applique.

Un établissement peut publier les deux. Le menu du jour ne remplace pas
nécessairement la carte permanente.

## 4.2 Fiche d'un article alimentaire

Une fiche peut contenir :

-   Identifiant unique.
-   Nom de l'article.
-   Description.
-   Catégorie alimentaire.
-   Une ou plusieurs photographies.
-   Prix et devise.
-   Type de vente : unité, portion, poids, volume, lot ou
    conditionnement.
-   Quantité disponible, si elle est connue.
-   État de disponibilité.
-   Période et horaires de disponibilité.
-   Temps estimé de préparation, si applicable.
-   Options et personnalisations autorisées.
-   Ingrédients et allergènes déclarés, si disponibles.
-   Conditions de conservation ou informations utiles, si pertinentes.
-   Établissement vendeur.
-   Historique des modifications et de validation.

Les champs doivent être adaptés au type de produit. Un plat préparé n'a
pas exactement les mêmes informations qu'un sac de riz ou qu'un
kilogramme de poisson.

## 4.3 Options et personnalisation

Pour les plats préparés, l'établissement peut proposer des choix :

-   Taille ou portion.
-   Accompagnement.
-   Niveau d'épices.
-   Ingrédients à retirer ou à ajouter.
-   Cuisson ou préparation particulière, si l'établissement la propose.
-   Boisson ou supplément.

Chaque option peut avoir un prix additionnel, une limite de choix et une
disponibilité propre.

Le prix final doit être calculé et présenté avant l'envoi de la
commande.

## 4.4 Disponibilité

Un article peut être :

-   Disponible.
-   Disponible en quantité limitée.
-   Épuisé.
-   Indisponible temporairement.
-   Disponible à partir d'une heure donnée.
-   Disponible uniquement certains jours.
-   Masqué ou archivé.

Une modification de disponibilité doit être propagée aux pages publiques
et aux parcours de commande. Une commande déjà acceptée ne doit pas être
modifiée silencieusement.

# 5. Comptes professionnels et fournisseurs alimentaires

Y-Food accueille des vendeurs spécialisés dans l'alimentaire.

Les catégories professionnelles peuvent inclure :

-   Établissement de restauration.
-   Commerce alimentaire.
-   Producteur ou transformateur.
-   Fournisseur alimentaire.
-   Grossiste alimentaire.
-   Distributeur alimentaire.

Un fournisseur ou grossiste inscrit comme tel doit vendre exclusivement
des denrées alimentaires dans le périmètre de Y-Food. Les produits non
alimentaires ne doivent pas être publiables sous ce statut.

Le fournisseur peut présenter :

-   Les denrées proposées.
-   Les catégories et origines déclarées.
-   Les formats et conditionnements.
-   Les unités de vente.
-   Les quantités disponibles.
-   Les prix et tarifs par volume.
-   Les quantités minimales de commande.
-   Les conditions de vente et de livraison.
-   Les périodes de disponibilité.

Les règles de partage ou de mise en relation entre professionnels
doivent préserver l'identité du vendeur réel, les conditions
commerciales acceptées et l'historique des échanges.

# 5 bis. Inscription, boutique, personnel (parcours simplifié)

Le parcours doit être utilisable par toute personne qui sait se servir de WhatsApp.

-   **Connexion Google pour tous** : un bouton ouvre la fenêtre de choix du compte Google ; aucun mot de passe à
    créer. Le numéro de téléphone est demandé à la première commande ou dans le profil.
-   **Première visite** : page d'accueil de présentation, puis ouverture directe du catalogue (plats du jour) aux
    visites suivantes.
-   **Devenir revendeur / créer une boutique** : la personne complète d'abord son profil (photo, nom, téléphone,
    WhatsApp, adresse, position sur la carte, présentation), puis crée sa **structure** (logo, adresse,
    téléphones et emails propres à la structure, registre de commerce facultatif), puis ses **établissements**
    (restaurants), chacun avec ses menus du jour, son personnel et sa comptabilité.
-   **Barre latérale pro** : options client (commander, se faire livrer), puis *Gestion* (Structure,
    Établissements, Personnel, Comptabilité) et *Paramètres → Profil* ; les postes de travail (caisse, cuisine,
    service, retrait, livraisons) apparaissent selon les permissions de chacun.
-   **Personnel** : un tableau (rôle, nom, téléphone, restaurant, état) et un bouton « Ajouter personnel » qui
    ouvre une fenêtre (restaurant + rôle + email). La personne reçoit un lien d'inscription et se retrouve
    rattachée au restaurant. Ajoutée par le **propriétaire** : active tout de suite. Ajoutée par un **gérant** :
    **inactive jusqu'à l'accord du propriétaire** (avisé dans la messagerie interne et sur WhatsApp). Une même
    personne peut travailler dans plusieurs restaurants.
-   **WhatsApp** : les notifications importantes (commande payée, à valider, prête, livrée, remboursement,
    validation d'une fiche, personnel à approuver) sont doublées sur WhatsApp pour les personnes qui l'ont
    accepté (modèles officiels Meta, envoi par le worker).

# 6. Validation par Y-GPU (aucun modèle dans Y-Food)

Y-Food ne contient aucun modèle, aucune inférence, aucun entraînement ni moteur de repli : tout élément créé ou
modifié (structure, établissement, plat, menu, rubrique, ingrédient, fournisseur) est **enregistré inactif** et
envoyé de façon asynchrone au serveur GPU Cons (**Y-GPU**, modèle vision-langage) avec ses textes et des liens
signés vers ses photos. Y-GPU juge la cohérence image / texte, l'adéquation au site (alimentation) et le contenu
interdit. **Règle de base : tout se vend, sauf ce qui est interdit aux mineurs** (sexe, pornographie, nudité,
contenu indécent), ainsi que la violence et l'arnaque.

-   **Accepté** : l'élément est activé et publié automatiquement (l'établissement complet passe en ligne).
-   **Refusé** : le créateur est avisé de ce qu'il doit corriger ; une correction repart en validation.
-   **Indécis** : l'administrateur système **dashwood** est avisé et tranche (« À trancher »).
-   **Y-GPU indisponible** : l'élément attend (nouvel essai espacé) ; au-delà d'un nombre d'essais, dashwood est
    avisé. Un plat sans photo est refusé sans appel à Y-GPU.

La validation Y-Food doit être spécialisée dans la détection et la
cohérence des offres alimentaires.

Elle ne doit pas se limiter à vérifier qu'une image est lisible ou
qu'une description est bien rédigée.

## 6.1 Contrôles attendus

Pour chaque article, le système doit vérifier autant que possible :

1.  **Nature alimentaire :** l'article présenté est-il bien un aliment,
    une boisson ou une offre alimentaire autorisée ?
2.  **Cohérence image-produit :** la photographie représente-t-elle
    vraisemblablement le produit annoncé ?
3.  **Cohérence description-produit :** le texte décrit-il le même
    produit que le nom et la catégorie ?
4.  **Cohérence catégorie-produit :** la catégorie choisie
    correspond-elle à l'article ?
5.  **Cohérence contexte-vendeur :** l'offre est-elle compatible avec le
    type d'établissement ou de fournisseur ?
6.  **Cohérence des variantes :** les options proposées
    correspondent-elles réellement à l'article ?
7.  **Qualité de publication :** l'image et les informations sont-elles
    suffisamment exploitables pour être présentées au client ?

Exemples de refus ou de mise en revue : - Un vendeur alimentaire publie
un téléphone ou un vêtement. - Une photographie de chaussure accompagne
une fiche « poisson frais ». - Une fiche annonce du riz mais la
photographie montre un produit sans rapport. - Un vendeur déclaré comme
fournisseur alimentaire publie des articles non alimentaires. - Une
description contredit le nom ou la catégorie sélectionnée.

## 6.2 Limites et décision

Y-GPU fournit une évaluation et des motifs. Il ne doit pas inventer des
caractéristiques non visibles ou non déclarées, notamment l'origine, la
fraîcheur, la composition exacte, la conformité sanitaire ou la sécurité
de consommation.

Les résultats peuvent être : - Accepté automatiquement selon le niveau
de confiance et les règles définies. - Refusé avec motif explicite. -
Mis en attente de vérification humaine.

Les cas incertains sont transmis à l'administrateur système (dashwood). Le
vendeur peut corriger sa fiche et la soumettre à nouveau.

La validation d'une photographie ne constitue pas une certification
sanitaire du produit ou de l'établissement.

# 7. Commandes alimentaires

## 7.1 Création d'une commande

Le client sélectionne un établissement, les articles disponibles, les
quantités et les options. Il choisit ensuite le mode de réception :

-   Consommation sur place.
-   Retrait à l'établissement.
-   Livraison à une adresse extérieure, lorsque le service est
    disponible.

La commande conserve un instantané des articles, prix, options,
quantités et informations nécessaires. Une modification ultérieure du
catalogue ne doit pas réécrire une commande déjà passée.

## 7.2 Vérification par la caisse

À la réception, la commande apparaît dans l'espace de caisse.

Le caissier ou l'employé habilité : - Consulte le détail de la
commande. - Vérifie la disponibilité réelle des plats ou produits. -
Vérifie les quantités et les options. - Confirme les éléments
disponibles. - Refuse ou propose une correction lorsque certains
éléments ne peuvent pas être fournis. - Valide la commande pour lancer
sa préparation.

La validation de disponibilité est une étape métier explicite. Une
commande non confirmée ne doit pas être envoyée comme commande ferme en
cuisine.

Toute proposition de remplacement ou de modification doit être acceptée
par le client avant de changer le montant ou le contenu de la commande.

## 7.3 Préparation en cuisine

Après validation par la caisse, la commande est transmise à l'espace
cuisine.

Le cuisinier reçoit : - Une notification. - Le numéro de commande. - Les
articles et quantités. - Les personnalisations et instructions. - Les
éventuelles contraintes de temps. - Le mode de réception prévu.

Le cuisinier prend en charge la préparation, puis indique son état. Une
fois la préparation terminée, il valide la fin de préparation dans le
système.

## 7.4 Remise au serveur ou à Y-Transit

Après validation de la préparation :

-   **Consommation sur place :** la commande est transmise à l'espace
    serveur. Le serveur reçoit une notification, récupère les plats et
    les remet à la table ou au client.
-   **Livraison extérieure :** la commande est transmise à Y-Transit par
    l'intégration prévue. Y-Transit sélectionne le meilleur livreur
    disponible selon ses propres règles métier et organise la livraison.
-   **Retrait par le client :** la commande passe dans un état « prête
    au retrait » et le client est notifié.

La remise au serveur, au livreur ou au client doit être enregistrée afin
de conserver une trace du transfert de responsabilité.

## 7.5 États de commande

Les états doivent être explicites et horodatés. Base proposée :

-   `created` : commande créée par le client.
-   `received` : commande reçue par l'établissement.
-   `availability_check` : vérification en cours à la caisse.
-   `awaiting_customer_confirmation` : une modification est proposée au
    client.
-   `confirmed` : disponibilité confirmée et commande acceptée.
-   `rejected` : commande refusée, avec motif.
-   `in_preparation` : préparation commencée.
-   `preparation_completed` : préparation terminée et validée par la
    cuisine.
-   `awaiting_service` : en attente de remise au serveur.
-   `ready_for_pickup` : prête à être retirée.
-   `handoff_to_transit` : demande de livraison transmise à Y-Transit.
-   `delivering` : livraison prise en charge et en cours, état
    communiqué par Y-Transit.
-   `served` : commande remise au client sur place.
-   `delivered` : livraison confirmée par Y-Transit.
-   `cancelled` : commande annulée selon les règles applicables.
-   `incident` : incident nécessitant une intervention.

Les transitions doivent être contrôlées côté backend. Un utilisateur ne
peut pas sauter arbitrairement une étape ou valider un état qui ne
relève pas de son rôle.

# 8. Postes de travail, rôles et permissions

Le gérant configure les postes selon la taille et l'organisation de son
établissement.

Postes standards proposés :

**Gérant** - Configure l'établissement, les utilisateurs, les postes et
les permissions. - Gère les menus, prix et disponibilités. - Supervise
les commandes et les opérations. - Consulte les rapports.

**Caissier** - Reçoit les commandes. - Vérifie la disponibilité. -
Confirme, refuse ou demande une correction. - Suit les paiements et les
opérations de caisse selon ses droits.

**Cuisinier** - Reçoit les commandes confirmées. - Consulte les détails
de préparation. - Accepte la prise en charge. - Déclare le début et la
fin de préparation.

**Serveur** - Reçoit les commandes préparées destinées à la consommation
sur place. - Identifie la table ou le client. - Confirme la remise du
plat.

**Responsable de retrait** - Reçoit les commandes à emporter. - Confirme
la remise au client.

**Responsable de livraison interne** - Peut superviser la transmission
des commandes vers Y-Transit, sans remplacer les fonctions de sélection
et d'affectation de Y-Transit.

Les postes ne sont pas obligatoirement attribués à des personnes
différentes. Le gérant peut : - Affecter plusieurs postes à une
personne. - Affecter un poste à plusieurs personnes. - Créer des postes
personnalisés. - Définir les permissions par action. - Réorganiser les
postes sans perdre l'historique.

Une personne cumulant caisse et cuisine ne doit recevoir que les actions
correspondant aux postes qui lui sont attribués.

# 9. Gestion locale, stocks et approvisionnement

La gestion locale doit permettre de suivre les denrées et les opérations
de l'établissement.

Fonctions possibles : - Référentiel des ingrédients et produits
vendus. - Unités de mesure et conversions contrôlées. - Entrées et
sorties de stock. - Achats auprès des fournisseurs alimentaires. -
Inventaires. - Pertes, casse et produits périmés déclarés. - Seuils
d'alerte. - Suivi des lots et dates lorsque l'établissement choisit de
les gérer. - Historique des mouvements. - Rapports de consommation et de
vente.

Pour les plats préparés, une recette peut associer un plat à des
ingrédients et à des quantités théoriques. La décrémentation automatique
des ingrédients doit être activée et configurée par l'établissement ;
elle ne doit pas être supposée exacte sans recettes et unités fiables.

La disponibilité commerciale d'un plat et le stock réel de ses
ingrédients sont deux notions liées, mais distinctes.

# 10. Gestion commerciale et comptabilité

Les principes comptables de Y-Shops sont conservés comme base : -
Comptabilité propre à chaque établissement. - Vue consolidée pour un
propriétaire possédant plusieurs établissements. - Enregistrement des
ventes, achats, dépenses, recettes et paiements. - Distinction entre
commande, vente, paiement encaissé et remboursement. - Journal
d'événements. - Clôtures périodiques. - Corrections traçables sans
effacer l'opération initiale. - Contrôles de cohérence et piste d'audit.

Les montants de commande, les frais de livraison Y-Transit, les
commissions et les règlements sont distingués.
Y-Food ne comptabilise jamais comme revenu de l'établissement une
somme qui revient à un autre acteur.

**Paiements centralisés.** Le client paie une seule fois sur Y-Food (plats + frais de service + livraison) par
l'agrégateur **PayDunya** (Wave, Orange Money, Free Money, carte). À la remise effective de chaque commande, la
plateforme retient sa commission sur les plats (par défaut 100 F par commande) et sur la livraison (100 F par
panier), puis **reverse** le reste au restaurant (sur son numéro Wave / Orange Money) et à Y-Transit, par
reversements groupés périodiques. Sans numéro de reversement, la somme attend et le propriétaire est avisé.
Commissions et périodicité sont des paramètres versionnés de la plateforme. Tant que les clés PayDunya ne sont
pas fournies, un **mode simulation** permet les essais de bout en bout (aucun argent réel ; interdit en
production).

# 11. Abonnements et services

Les règles commerciales générales de Y-Shops peuvent servir de base à
Y-Food : - Packages de publication. - Capacités de pages/établissements
et de fiches publiées. - Durées d'abonnement, expiration et
notifications. - Conservation des données après expiration.
La validation par Y-GPU n'est pas facturée à l'établissement (la facturation et la contribution GPU relèvent de
GPUServeur).

Toutefois, le dimensionnement des packages Y-Food doit tenir compte des
menus, cartes, variantes et offres temporaires. Un plat du jour et une
fiche de produit permanent ne doivent pas nécessairement consommer une
capacité de la même manière. La grille tarifaire et le mode de comptage
doivent être confirmés avant leur implémentation.

Les tarifs historiques de Y-Shops ne sont donc pas automatiquement
déclarés comme tarifs définitifs de Y-Food.

# 12. Avis, popularité et qualité de service

Y-Food peut mesurer : - Consultations des établissements et articles. -
Interactions et favoris. - Commandes confirmées. - Temps de traitement
par étape. - Annulations et motifs. - Évaluations clients. - Fiabilité
des informations de disponibilité. - Qualité du service et respect des
délais annoncés.

Les indicateurs doivent distinguer la qualité de l'établissement, la
préparation et la livraison. Les performances de Y-Transit ne doivent
pas être imputées automatiquement au restaurant.

# 13. Sécurité, confidentialité et traçabilité

-   Les clients ne voient que les informations publiques et celles de
    leurs commandes.
-   Les employés accèdent uniquement aux fonctions correspondant à leurs
    permissions.
-   Les données financières sont protégées et historisées.
-   Les actions sensibles sont attribuées à un utilisateur.
-   Les changements de prix, de disponibilité et d'état de commande sont
    tracés.
-   Les notifications ne doivent pas exposer de données personnelles
    inutiles.
-   Les données des établissements ne sont pas supprimées à cause d'une
    simple expiration d'abonnement.

# 14. Décisions prises et points à préciser

Décisions prises :

-   **Annulation** : le client annule librement tant que la caisse n'a pas validé sa commande ; il est alors
    remboursé automatiquement (part de ce restaurant ; la livraison aussi si tout le panier est annulé).
    Après validation par la caisse, le plat est engagé.
-   **Paiement** : en ligne, avant préparation, centralisé par la plateforme (voir §10).
-   **Panier multi-restaurants** : un seul paiement, une commande par restaurant, **une seule livraison** ;
    le livreur voit tous les colis et tous les points de collecte et accepte tout ou rien. Sur place et à
    emporter : un seul restaurant par commande.
-   **Livraison** : tarif de la grille Y-Transit (forfait + prix au km sur la tournée complète + supplément par
    arrêt supplémentaire), affiché avant paiement ; pas de négociation au lancement (prime automatique payée
    par la plateforme si aucun livreur n'accepte, côté Y-Transit).
-   **Cartes** : OpenStreetMap + OSRM (auto-hébergeables), épingle sur la carte et champ « repère ».

Les sujets suivants devront encore être arbitrés

:   -   Gestion des commandes programmées et des
        réservations. - Gestion des tables et des additions séparées. -
        Règles exactes de stock et de recettes. - Champs alimentaires
        obligatoires selon la catégorie. - Durées de conservation et
        politique de données. - Grille tarifaire propre à Y-Food. -
        Règles de partage et d'approvisionnement entre professionnels.

# 15. Conclusion

Y-Food doit offrir un environnement métier cohérent pour les restaurants
et les autres structures alimentaires. La page dédiée, le menu du jour,
le catalogue permanent, la validation alimentaire et le parcours de
commande constituent le cœur du produit.

La plateforme doit rester modulaire et permettre à chaque établissement
d'organiser ses postes de travail selon sa taille. La livraison
extérieure est déléguée à Y-Transit, avec une intégration traçable entre
les deux systèmes.
