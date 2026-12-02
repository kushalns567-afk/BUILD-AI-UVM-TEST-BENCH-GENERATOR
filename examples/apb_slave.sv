`timescale 1ns/1ps

module apb_slave #(
    parameter int ADDR_W = 8,
    parameter int DATA_W = 32
) (
    input  logic              pclk,
    input  logic              presetn,
    input  logic              psel,
    input  logic              penable,
    input  logic              pwrite,
    input  logic [ADDR_W-1:0] paddr,
    input  logic [DATA_W-1:0] pwdata,
    output logic [DATA_W-1:0] prdata,
    output logic              pready,
    output logic              pslverr
);
    // Four 32-bit registers mapped at word offsets 0x00, 0x04, 0x08, 0x0C
    logic [DATA_W-1:0] reg_file [0:3];
    logic              addr_valid;

    assign addr_valid = (paddr[ADDR_W-1:4] == '0) && (paddr[1:0] == 2'b00);
    assign pready     = 1'b1;

    always_ff @(posedge pclk or negedge presetn) begin
        if (!presetn) begin
            reg_file[0] <= '0;
            reg_file[1] <= '0;
            reg_file[2] <= '0;
            reg_file[3] <= '0;
            prdata      <= '0;
            pslverr     <= 1'b0;
        end else begin
            pslverr <= 1'b0;
            if (psel && penable) begin
                if (!addr_valid) begin
                    pslverr <= 1'b1;
                    prdata  <= 32'hDEAD_BEEF;
                end else if (pwrite) begin
                    reg_file[paddr[3:2]] <= pwdata;
                end else begin
                    prdata <= reg_file[paddr[3:2]];
                end
            end
        end
    end
endmodule
