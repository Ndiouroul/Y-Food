import {new_data_converse_form} from "../components/ui/add_data_converse.js";
import{notifManager, envoyerFormulaire} from "../components/features/features.js"
import {bloc_state, bloc_data, bloc_entrainement, bloc_ingestion, bloc_meteo, bloc_model, bloc_processing} from "../components/ui/dashboard.js";
import {gererStatutFichierUnique} from "../components/features/dashboard.js";

const socket = io("http://localhost:5000", {
    transports: ["websocket", "polling"]
});
let index_action = 0

socket.on("connect", () => {
    console.log("🟢 Connected to server");
});

socket.on("disconnect", () => {
    console.log("🔴 Disconnected");
});

socket.on("back-working-events-tracking", (data) => {
    console.log("handler:", JSON.stringify(data));
    if (data['source'] === 'geonames'){
        actionProgressBarGeonames(data)
    }else{
        console.log("Nada")
    }
});


function actionProgressBarGeonames(value) {
    const container = $('#ingestion.txt-fieldset #geonames')
    const cdc = container.find("#count-downloaded-country")
    const tdc = container.find("#text-downloaded-country")
    const bdc = container.find("#body-geonames")
    if (value['counter'] > 1){
        cdc.text(value['counter'])
        tdc.text("pays téléchargés")
    }else{
        cdc.text(value['counter'])
        tdc.text("pays téléchargé")
    }
    let bloc = `
        <div class="flex flex-col w-full h-auto p-2">
            <p><span class="text-blue-600 font-bold">${value['done']}</span></p>
            
       </div>
    `
    bdc.prepend(bloc)
    index_action ++;
}

let option_ingestion = $('#ingestion')
let option_entrainement = $('#entrainement')
let option_models = $('#models')
let option_datas = $('#datas')
let option_meteo = $('#meteo')
let option_processing = $('#processing')
let option_etat = $('#etat')
let bloc_main = $('#bloc-main')


bloc_meteo(bloc_main[0])
option_ingestion.on('click',  ()=>{
    bloc_ingestion(bloc_main[0])
    $("#form-ingestion-files").on('submit', function (event){
        event.preventDefault()
        envoyerFormulaire('form-ingestion-files', '/ingestion', 'POST', $('#bloc-loader-files #loader'), $('#bloc-loader-files #alerte-files'))
    })
    $("#form-ingestion-youtube").on('submit', function (event){
        event.preventDefault()
        envoyerFormulaire('form-ingestion-youtube', '/ingestion', 'POST', $('#bloc-loader-youtube #loader'), $('#bloc-loader-youtube #alerte-youtube'))
    })
    $("#form-ingestion-magnet").on('submit', function (event){
        event.preventDefault()
        envoyerFormulaire('form-ingestion-magnet', '/ingestion', 'POST', $('#bloc-loader-magnet #loader'), $('#bloc-loader-magnet #alerte-magnet'))
    })
    $("#form-ingestion-scraper").on('submit', function (event){
        event.preventDefault()
        envoyerFormulaire('form-ingestion-scraper', '/ingestion', 'POST', $('#bloc-loader-scraper #loader'), $('#bloc-loader-scraper #alerte-scraper'))
    })
})
option_entrainement.on('click',  ()=>{
    bloc_entrainement(bloc_main[0])
})
option_models.on('click',  ()=>{
    bloc_model(bloc_main[0])
})
option_datas.on('click',  ()=>{
    bloc_data(bloc_main[0])
})
option_meteo.on('click',  ()=>{
    bloc_meteo(bloc_main[0])
})
option_processing.on('click',  ()=>{
    bloc_processing(bloc_main[0])
})
option_etat.on('click',  ()=>{
    bloc_state(bloc_main[0])
})


