# Y-Food

## README 2 --- Architecture opérationnelle et fonctionnement des services

**Version :** 1.0 --- Base opérationnelle initiale\
**Projet :** Y-Food\
**Dépendance externe :** Y-Transit pour les livraisons

------------------------------------------------------------------------

# 1. Objectif du document

Ce document décrit le fonctionnement opérationnel de Y-Food : création
des comptes, publication des offres alimentaires, validation, réception
des commandes, organisation des postes, préparation, remise au client et
échanges avec Y-Transit.

Le backend Y-Food reste l'autorité métier pour les établissements, les
menus, les articles et les étapes qui se déroulent dans l'établissement.
Y-Transit reste l'autorité métier pour l'affectation des livreurs et
l'exécution de la livraison.

# 2. Domaines opérationnels

Les principaux domaines sont :

1.  Comptes et établissements.
2.  Pages publiques et QR codes.
3.  Menus du jour et catalogues permanents.
4.  Fournisseurs et approvisionnement alimentaire.
5.  Validation par Y-GPU (asynchrone, aucun modèle dans Y-Food).
6.  Gestion des disponibilités.
7.  Commandes et caisse.
8.  Préparation en cuisine.
9.  Service sur place et retrait.
10. Intégration livraison Y-Transit.
11. Paiements, comptabilité et facturation.
12. Notifications et messagerie.
13. Statistiques, contrôle et archivage.

# 3. Inscription et qualification d'un professionnel

## 3.1 Création du compte

Toute personne se connecte avec Google (fenêtre de choix du compte). Pour vendre, elle choisit « Devenir
revendeur / créer une boutique » : profil complet (photo, nom, téléphone, WhatsApp, adresse, position), puis
**structure** (logo, adresse, téléphones et emails propres, registre de commerce facultatif), puis un ou
plusieurs **établissements**. Structure et établissements sont enregistrés inactifs et validés par Y-GPU ;
l'établissement complet (adresse, position sur la carte, horaires, modes de réception, contact) est mis en ligne
automatiquement dès l'acceptation.

Le système conserve une identité de compte commune, mais chaque
établissement possède ses paramètres, ses employés, ses offres et ses
opérations.

## 3.2 Qualification alimentaire

À l'inscription et lors des contrôles nécessaires, Y-Food vérifie que
l'activité déclarée entre dans le périmètre alimentaire autorisé.

Les fournisseurs et grossistes doivent être qualifiés comme vendeurs
exclusivement alimentaires sur Y-Food. Les contrôles de leurs fiches
doivent empêcher la publication de marchandises sans rapport avec
l'alimentation.

Une activité ou une fiche incertaine peut être placée en attente de
contrôle humain.

# 4. Création et configuration d'un établissement

Le propriétaire ou le gérant : 1. Crée l'établissement. 2. Renseigne son
nom, son type, sa description et ses coordonnées. 3. Définit ses
horaires. 4. Configure les modes de réception : sur place, retrait et/ou
livraison. 5. Définit les zones de livraison à proposer à Y-Transit, si
ce service est activé. 6. Configure les règles de commande. 7. Crée ou
affecte les postes de travail. 8. Invite les employés et attribue leurs
permissions. 9. Publie la page après les validations requises.

Chaque établissement reçoit un identifiant et un QR code. Le QR code
renvoie vers sa page publique.

# 5. Publication du menu du jour et du catalogue

## 5.1 Menu du jour

Le responsable peut créer un menu pour une date ou une période. Il
ajoute les plats, prix, images, descriptions, quantités éventuelles,
horaires de disponibilité et options.

Le menu peut être préparé à l'avance et publié à l'heure définie. À la
fin de sa période, il devient expiré ou archivé sans perdre son
historique.

## 5.2 Catalogue permanent

Les produits permanents sont organisés par catégories. Ils peuvent être
disponibles tous les jours ou selon un calendrier défini.

## 5.3 Mise à jour des disponibilités

Le personnel habilité peut déclarer un article épuisé ou temporairement
indisponible. La mise à jour doit être immédiatement prise en compte
pour les nouvelles commandes.

Pour éviter les commandes simultanées au-delà des quantités disponibles,
le backend doit appliquer des contrôles transactionnels ou des
réservations temporaires de quantité. La durée de réservation et son
expiration doivent être configurées.

# 6. Pipeline de validation alimentaire

Lorsqu'une fiche est créée ou modifiée :

1.  Le backend enregistre une version de travail.
2.  Les images et informations nécessaires sont référencées.
3.  Un événement de validation est publié.
4.  Le worker de validation prépare les données.
5.  Y-GPU examine la nature alimentaire, l'image, le nom, la description, la catégorie, le contexte du
    vendeur et le contenu interdit aux mineurs ; il répond tout de suite ou plus tard (rappel signé).
6.  Le résultat revient avec une décision (accepté, refusé, indécis) et des motifs.
7.  Le backend applique la décision : accepté → publié ; refusé → le créateur est avisé de ce qu'il doit
    corriger ; indécis → l'administrateur système « dashwood » tranche.
8.  Y-GPU injoignable : la fiche attend (essais espacés), dashwood est avisé au-delà d'un seuil.
9.  Le vendeur est notifié (messagerie interne, email, WhatsApp).

Une modification substantielle d'image, de nom, de catégorie ou de
description peut déclencher une nouvelle validation.

La validation doit être versionnée : le résultat d'une ancienne version
ne doit pas valider silencieusement une nouvelle version de la fiche.

# 7. Organisation des postes de travail

## 7.1 Configuration par le gérant

Le gérant crée les postes et affecte les utilisateurs. Les postes
standards sont caisse, cuisine, service, retrait et gestion.

Un employé peut cumuler plusieurs postes. Un poste peut être assuré par
plusieurs employés. Les permissions sont contrôlées action par action.

## 7.2 Routage des tâches

Le système distribue les commandes selon : - L'établissement concerné. -
Le mode de réception choisi. - L'état courant de la commande. - Les
postes configurés. - Les utilisateurs actifs et habilités.

Une notification doit être créée pour les destinataires concernés. La
notification n'est pas à elle seule une preuve de prise en charge :
l'action effective doit être enregistrée dans le système.

# 8. Cycle opérationnel d'une commande

## 8.1 Réception

Le client soumet sa commande. Le backend : - Vérifie que l'établissement
accepte les commandes. - Vérifie la structure de la commande et les
prix. - Attribue un identifiant unique. - Enregistre le mode de
réception. - Crée l'état `received`. - Notifie l'espace de caisse.

## 8.2 Contrôle à la caisse

Le caissier ouvre la commande et vérifie la disponibilité réelle de
chaque ligne.

Il peut : - Confirmer tous les articles. - Refuser la commande avec un
motif. - Signaler une rupture partielle. - Proposer une alternative ou
une modification.

Si une modification affecte le contenu ou le prix, la commande passe en
attente de réponse du client. Aucun changement unilatéral ne doit être
appliqué.

Après confirmation des disponibilités et des conditions, le caissier
valide la commande. Le backend enregistre l'utilisateur, la date et la
version confirmée, puis émet `order.confirmed`.

## 8.3 Transmission à la cuisine

À la confirmation : - La commande apparaît dans la file cuisine. - Les
cuisiniers habilités reçoivent une notification. - Les détails des
articles, options, quantités et instructions sont affichés. - Un
cuisinier peut prendre en charge la commande. - Le début de préparation
est horodaté.

La cuisine peut gérer plusieurs commandes simultanément. L'ordre de
traitement peut tenir compte de l'heure, du délai annoncé et des
priorités configurées, mais ne doit pas changer arbitrairement les
engagements déjà communiqués au client.

## 8.4 Fin de préparation

Lorsque tous les éléments sont prêts, le cuisinier valide la fin de
préparation.

Le backend vérifie que les lignes requises sont terminées, enregistre
l'employé responsable et émet `order.preparation_completed`.

La commande est ensuite routée selon son mode de réception.

## 8.5 Consommation sur place

Pour une commande sur place : 1. La commande est envoyée à l'espace
serveur. 2. Le serveur reçoit une notification. 3. Il consulte la table
ou l'identifiant du client. 4. Il récupère la commande préparée. 5. Il
remet les plats au client. 6. Il confirme la remise dans Y-Food.

L'état final de service est `served`. Si une commande est composée de
plusieurs services ou vagues de plats, le système pourra suivre les
lignes individuellement tout en conservant un état global.

## 8.6 Retrait

Pour une commande à emporter : 1. La cuisine valide la préparation. 2.
La commande passe à `ready_for_pickup`. 3. Le client reçoit une
notification. 4. Le personnel remet la commande. 5. La remise est
confirmée avec un événement horodaté.

## 8.7 Livraison extérieure

Pour une commande à livrer : 1. La cuisine valide la préparation. 2.
Y-Food prépare un dossier de livraison contenant les informations
nécessaires. 3. Le backend transmet la demande à Y-Transit. 4. Y-Transit
accuse réception ou retourne une erreur exploitable. 5. Y-Transit
recherche et sélectionne le livreur selon ses règles métier. 6.
Y-Transit communique les changements d'état utiles à Y-Food. 7. Y-Food
met à jour l'affichage de la commande et informe le client et
l'établissement. 8. La livraison est terminée lorsque Y-Transit confirme
la remise au destinataire.

La sélection du livreur appartient à Y-Transit. Y-Food ne doit pas
dupliquer son algorithme ni affecter directement un livreur.

# 9. États, transitions et responsabilités

Les transitions sont contrôlées par le backend. Chaque changement
conserve l'état précédent, le nouvel état, l'acteur, l'heure, le motif
éventuel et l'identifiant de corrélation.

  -----------------------------------------------------------------------
  Transition              Acteur autorisé         Action
  ----------------------- ----------------------- -----------------------
  Créée → reçue           Backend                 Enregistrer et notifier
                                                  la caisse

  Reçue → contrôle        Caisse                  Ouvrir la vérification
  disponibilité                                   

  Contrôle → confirmée    Caisse                  Confirmer les articles
                                                  disponibles

  Contrôle → attente      Caisse                  Soumettre une
  client                                          proposition

  Confirmée → en          Cuisine                 Prendre en charge et
  préparation                                     démarrer

  En préparation →        Cuisine                 Valider la fin
  préparation terminée                            

  Préparation terminée →  Backend                 Notifier le serveur
  à servir                                        

  À servir → servie       Serveur                 Confirmer la remise

  Préparation terminée →  Backend                 Notifier le client
  prête au retrait                                

  Prête au retrait →      Personnel habilité      Confirmer le retrait
  remise effectuée                                

  Préparation terminée →  Backend                 Envoyer la demande de
  transmise à Y-Transit                           livraison

  Transmise → en          Y-Transit               Retour d'état du
  livraison                                       service externe

  En livraison → livrée   Y-Transit               Confirmation de
                                                  livraison
  -----------------------------------------------------------------------

Les événements externes doivent être authentifiés, dédupliqués et
associés à la commande concernée.

# 10. Intégration opérationnelle Y-Transit

Y-Food transmet à Y-Transit une demande de livraison après que la
commande est confirmée et préparée, selon la règle opérationnelle
retenue pour le lancement.

Le contrat d'échange doit prévoir au minimum : - Identifiant de commande
Y-Food. - Identifiant d'établissement. - Point de collecte et
coordonnées nécessaires. - Adresse ou point de destination. - Contact du
destinataire selon les autorisations. - Nombre de colis ou description
logistique utile. - Instructions de remise. - Montant à collecter,
uniquement si applicable et explicitement défini. - Contraintes
temporelles. - Référence de corrélation et clé d'idempotence.

Y-Transit retourne : - Confirmation ou refus de prise en charge. -
Identifiant de mission Y-Transit. - État de recherche du livreur. -
Livreur affecté, si cette information est autorisée à être
communiquée. - États de collecte et de livraison. - Motifs d'échec ou
d'incident. - Preuve ou confirmation de remise selon les capacités de
Y-Transit.

Les noms exacts des champs et les endpoints seront définis dans le
contrat API commun. Les données personnelles doivent être limitées au
strict nécessaire.

# 11. Paiements et rapprochement

Le système distingue : - Montant des produits alimentaires. - Options et
suppléments. - Remises. - Frais de livraison facturés au client. -
Commissions ou frais de service éventuels. - Somme revenant à
l'établissement. - Somme revenant à Y-Transit ou à un autre
prestataire. - Montant encaissé, restant dû ou remboursé.

Modèle retenu : **paiement centralisé**. Le client paie une seule fois (plats + frais de service + livraison)
via PayDunya ; la confirmation vient uniquement de la notification serveur vérifiée (jamais d'une redirection
du navigateur). À la remise effective, une **répartition** est enregistrée par commande et par bénéficiaire
(restaurant : plats moins commission ; Y-Transit : livraison moins commission, une fois par panier). Le worker
regroupe les répartitions en **reversements** périodiques (numéro Wave / Orange Money de l'établissement, compte
de Y-Transit). Annulation ou refus d'une commande payée : remboursement automatique de sa part. Chaque
mouvement est transmis au service comptable (livres de l'établissement et livres de la plateforme).

Les événements de paiement doivent être idempotents et rapprochables
entre Y-Food et Y-Transit.

# 12. Notifications

Les notifications sont émises selon les événements métier : - Nouvelle
commande pour la caisse. - Commande confirmée pour la cuisine. -
Nouvelle tâche pour le serveur. - Commande prête pour le client. -
Demande de livraison transmise à Y-Transit. - Livreur trouvé ou mission
prise en charge, selon les retours autorisés. - Collecte et livraison
confirmées. - Incident, refus ou annulation. - Personnel ajouté par un gérant, à approuver par le
propriétaire. - Résultat de la validation d'une fiche.

Les notifications importantes sont aussi envoyées sur **WhatsApp** (API officielle Meta, modèle utilitaire
« notification » : titre, détail, lien) aux personnes qui l'ont accepté ; l'envoi est fait par le worker, jamais
pendant la requête.

Les notifications doivent être réessayables et ne doivent pas provoquer
une deuxième commande ou une deuxième mission en cas de répétition.

# 13. Gestion des erreurs et incidents

Exemples de cas à traiter : - Article épuisé pendant le contrôle. -
Employé indisponible. - Cuisine incapable de préparer une ligne. -
Notification non délivrée. - Échec de transmission à Y-Transit. -
Y-Transit ne trouve pas de livreur. - Client injoignable. - Livraison
interrompue. - Commande remise partiellement. - Paiement confirmé
tardivement ou en double.

Chaque incident doit être associé à un état, un responsable et une
procédure de résolution. Y-Food ne doit pas déclarer une commande livrée
sans confirmation fiable de Y-Transit.

# 14. Supervision et indicateurs

Indicateurs utiles : - Temps entre réception et validation caisse. -
Temps de préparation. - Temps d'attente avant remise. - Taux de rupture
après commande. - Taux de refus et d'annulation. - Temps de réponse de
Y-Transit. - Temps entre transmission et affectation du livreur. - Taux
de livraison terminée. - Nombre d'incidents par étape.

Les indicateurs doivent permettre d'identifier si un retard provient de
l'établissement, du client, du paiement ou de Y-Transit.

# 15. Reprise et continuité

Les commandes doivent pouvoir être retrouvées après une interruption.
Les événements doivent être persistés et les traitements asynchrones
rejouables sans créer de doublons.

Lors d'une reprise : - Reconstituer l'état depuis les événements
validés. - Vérifier les commandes bloquées. - Réconcilier les missions
de livraison auprès de Y-Transit. - Réémettre les notifications
nécessaires. - Ne jamais relancer une mission de livraison sans vérifier
si une mission existe déjà.

# 16. Conclusion

Le fonctionnement de Y-Food est organisé autour de la page alimentaire,
de la disponibilité réelle et d'une chaîne de commande contrôlée par les
postes de l'établissement. La caisse confirme la disponibilité, la
cuisine prépare, puis le serveur, le personnel de retrait ou Y-Transit
prend le relais.

Y-Transit conserve l'entière responsabilité de son processus de
sélection du meilleur livreur disponible et de l'exécution de la
livraison.
