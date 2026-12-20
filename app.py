import streamlit as st
import pandas as pd
import numpy as np
import requests
import gspread
from google.oauth2.service_account import Credentials
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

st.set_page_config(page_title="Dispecerat Carburanți - Rutare Automată", layout="wide")
st.title("🚛 Dispecerat Livrări Carburanți (Motorină & Benzină - 31.500 L)")

@st.cache_resource
def init_gsheets():
    scopes = [
        "https://googleapis.com",
        "https://googleapis.com"
    ]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_url(st.secrets["spreadsheet_url"])

try:
    sh = init_gsheets()
except Exception as e:
    st.warning("⚠️ Aplicația a pornit! Mai trebuie doar să adaugi datele tabelului Google Sheets în Setări -> Secrets.")
    st.stop()

def load_data():
    depozite = pd.DataFrame(sh.worksheet("Depozite").get_all_records())
    cisterne = pd.DataFrame(sh.worksheet("Cisterne").get_all_records())
    clienti = pd.DataFrame(sh.worksheet("Clienti").get_all_records())
    comenzi = pd.DataFrame(sh.worksheet("Comenzi").get_all_records())
    return depozite, cisterne, clienti, comenzi

df_depozite, df_cisterne, df_clienti, df_comenzi = load_data()

def get_distance_matrix(coords):
    loc_str = ";".join([f"{lon},{lat}" for lat, lon in coords])
    url = f"http://project-osrm.org{loc_str}?annotations=distance"
    r = requests.get(url).json()
    if r.get("code") == "Ok":
        return np.array(r["distances"], dtype=int)
    return None

def optimizeaza_depozit_produs(depozit_row, produs_nume, comenzi_grup, cisterne_disponibile):
    rute_pline = []
    comenzi_rest = []
    
    for _, row in comenzi_grup.iterrows():
        cant = int(row["Cantitate"])
        while cant >= 31500:
            rute_pline.append({"Client": row["Client"], "Cantitate": 31500})
            cant -= 31500
        if cant > 0:
            comenzi_rest.append({"ID": row["ID"], "Client": row["Client"], "Cantitate": cant})
            
    rezultate = []
    idx_cisterna = 0
    for rp in rute_pline:
        if idx_cisterna < len(cisterne_disponibile):
            nr_auto = cisterne_disponibile[idx_cisterna]
            idx_cisterna += 1
        else:
            nr_auto = "⚠️ NECESARĂ CISTERNĂ SUPLIMENTARĂ"
            
        c_info = df_clienti[df_clienti["Nume"] == rp["Client"]].iloc[0]
        gmaps_link = f"https://google.com{depozit_row['Lat']},{depozit_row['Lon']}/{c_info['Lat']},{c_info['Lon']}"
        rezultate.append({
            "Cisterna": nr_auto,
            "Produs": produs_nume,
            "Depozit": depozit_row["Nume"],
            "Traseu": f"1. {rp['Client']} (31.500 L)",
            "Total_Litri": 31500,
            "Grad_Umplere": "100%",
            "Link_Harta": gmaps_link
        })

    if not comenzi_rest:
        return rezultate

    coords = [(depozit_row["Lat"], depozit_row["Lon"])]
    demands = [0]
    
    for c in comenzi_rest:
        c_info = df_clienti[df_clienti["Nume"] == c["Client"]].iloc[0]
        coords.append((c_info["Lat"], c_info["Lon"]))
        demands.append(int(c["Cantitate"]))
        
    dist_matrix = get_distance_matrix(coords)
    if dist_matrix is None:
        st.error(f"Eroare la calculul distanțelor pentru {depozit_row['Nume']} - {produs_nume}.")
        return rezultate

    num_vehicles = 10
    manager = pywrapcp.RoutingIndexManager(len(dist_matrix), num_vehicles, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        return dist_matrix[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    transit_callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)

    def demand_callback(from_index):
        return demands[manager.IndexToNode(from_index)]

    demand_callback_index = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_callback_index,
        0,
        [31500] * num_vehicles,
        True,
        "Capacity"
    )

    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC

    solution = routing.SolveWithParameters(search_parameters)

    if solution:
        for v_id in range(num_vehicles):
            index = routing.Start(v_id)
            route_nodes = []
            route_load = 0
            while not routing.IsEnd(index):
                node_index = manager.IndexToNode(index)
                if node_index != 0:
                    route_nodes.append(node_index)
                    route_load += demands[node_index]
                index = solution.Value(routing.NextVar(index))
                
            if route_nodes:
                if idx_cisterna < len(cisterne_disponibile):
                    nr_auto = cisterne_disponibile[idx_cisterna]
                    idx_cisterna += 1
                else:
                    nr_auto = "⚠️ NECESARĂ CISTERNĂ SUPLIMENTARĂ"
                
                pasi = []
                waypoints = [f"{depozit_row['Lat']},{depozit_row['Lon']}"]
                for step_i, node in enumerate(route_nodes, 1):
                    c_obj = comenzi_rest[node - 1]
                    pasi.append(f"{step_i}. {c_obj['Client']} ({c_obj['Cantitate']:,} L)")
                    waypoints.append(f"{coords[node][0]},{coords[node][1]}")
                
                gmaps_link = "https://google.com" + "/".join(waypoints)
                rezultate.append({
                    "Cisterna": nr_auto,
                    "Produs": produs_nume,
                    "Depozit": depozit_row["Nume"],
                    "Traseu": " ➔ ".join(pasi),
                    "Total_Litri": route_load,
                    "Grad_Umplere": f"{round((route_load/31500)*100, 1)}%",
                    "Link_Harta": gmaps_link
                })
    return rezultate

tab1, tab2, tab3 = st.tabs(["📋 Comenzi & Optimizare Rute", "🏢 Clienți & Depozite", "🚛 Flotă Cisterne"])

with tab1:
    col1, col2 = st.columns([1, 2])
    
    with col1:
        st.subheader("➕ Adaugă Comandă Nouă")
        with st.form("form_comanda", clear_on_submit=True):
            data_livrare = st.date_input("Data livrării")
            depozit_ales = st.selectbox("Depozit încărcare", df_depozite["Nume"].tolist() if not df_depozite.empty else [])
            client_ales = st.selectbox("Client", df_clienti["Nume"].tolist() if not df_clienti.empty else [])
            produs_ales = st.radio("Produs", ["Motorină", "Benzină"], horizontal=True)
            cantitate = st.number_input("Cantitate (Litri)", min_value=500, max_value=200000, step=500, value=10000)
            submitted = st.form_submit_button("Salvează Comanda")
            
            if submitted:
                new_id = len(df_comenzi) + 1
                ws_comenzi = sh.worksheet("Comenzi")
                ws_comenzi.append_row([
                    new_id,
                    str(data_livrare),
                    depozit_ales,
                    client_ales,
                    produs_ales,
                    cantitate,
                    "In asteptare",
                    "",
                    ""
                ])
                st.success(f"Comandă salvată: {client_ales} - {cantitate} L {produs_ales}!")
                st.rerun()

    with col2:
        st.subheader("📦 Comenzi active în așteptare")
        if not df_comenzi.empty and "Status" in df_comenzi.columns:
            comenzi_active = df_comenzi[df_comenzi["Status"] == "In asteptare"]
            st.dataframe(comenzi_active[["ID", "Data", "Depozit", "Client", "Produs", "Cantitate"]], use_container_width=True)
            
            if st.button("🚀 CALCULEAZĂ ȘI OPTIMIZEAZĂ RUTELE ACUM", type="primary"):
                if comenzi_active.empty:
                    st.warning("Nu există comenzi în așteptare.")
                else:
                    cisterne_active = df_cisterne[df_cisterne["Activa"] == "DA"]["Nr_Inmatriculare"].tolist()
                    toate_rutele = []
                    
                    for (dep_nume, prod_nume), com_grup in comenzi_active.groupby(["Depozit", "Produs"]):
                        dep_row = df_depozite[df_depozite["Nume"] == dep_nume].iloc[0]
                        rute_grup = optimizeaza_depozit_produs(dep_row, prod_nume, com_grup, cisterne_active)
                        toate_rutele.extend(rute_grup)
                        alocate_acum = [r["Cisterna"] for r in rute_grup]
                        cisterne_active = [c for c in cisterne_active if c not in alocate_acum]
                    
                    st.subheader("✅ Rute Optimizate Generate")
                    df_rez = pd.DataFrame(toate_rutele)
                    st.dataframe(
                        df_rez,
                        column_config={
                            "Link_Harta": st.column_config.LinkColumn("Navigație Șofer", display_text="Deschide Traseu Maps")
                        },
                        use_container_width=True
                    )
        else:
            st.info("Nu există comenzi înregistrate momentan.")

with tab2:
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Depozite Încărcare")
        st.dataframe(df_depozite, use_container_width=True)
    with c2:
        st.subheader("Clienți")
        st.dataframe(df_clienti, use_container_width=True)

with tab3:
    st.subheader("Autocisterne Disponibile")
    st.dataframe(df_cisterne, use_container_width=True)
